"""RAG multimodal : recherche texte + image, fusion RRF, reranking, composant LangChain."""
# ============================================================================================
# RÔLE DU FICHIER : LA RECHERCHE (le « R » de RAG)
# À partir d'une question, retrouve les 5 extraits les plus utiles parmi ceux que l'utilisateur a le droit
# de lire. C'est le cœur de la qualité des réponses : un bon passage trouvé = une bonne réponse citée.
#
# LES ÉTAPES DE _get_relevant_documents
#   1. Préparation : si l'appareil est connu, son nom est retiré de la question (il sert déjà de filtre).
#   2. Recherche « hybride » et multimodale, en parallèle :
#        - texte -> passages anglais ; texte -> passages français ; texte -> légendes de figures ;
#        - texte -> images (CLIP) ; et, si une photo est fournie, photo -> images ressemblantes.
#   3. Fusion RRF (Reciprocal Rank Fusion) de ces listes en un seul classement.
#   4. Second contrôle d'accès (dans la base SQL), indépendant de Qdrant (« défense en profondeur »).
#   5. Reranking : le cross-encoder (adapté par fine-tuning) reclasse les candidats.
#   6. Équilibrage texte / figures, puis conversion en documents LangChain avec leurs métadonnées.
#
# POURQUOI UN COMPOSANT LANGCHAIN ?
# MultimodalRetriever hérite de BaseRetriever : il s'utilise comme n'importe quel retriever LangChain
# (retriever.invoke("question")), et ses appels apparaissent automatiquement dans les traces LangSmith.
# ============================================================================================
from __future__ import annotations

import json
import re
from functools import lru_cache

# Imports LangChain : le « Document » LangChain (texte + métadonnées) et la classe de base des retrievers.
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document as LCDocument
from langchain_core.retrievers import BaseRetriever
from sqlalchemy import select

# TYPES : catalogue des 12 types d'équipement (noms, synonymes, marques), défini dans corpus/equipment.py.
from corpus.equipment import TYPES
from medimaint.config import ROOT, get_settings
from medimaint.db import Element, session
from medimaint.rag import encoders, index
from medimaint.rag.query import strip_equipment, wants_figure


@lru_cache
def _french_titles() -> dict[str, list[str]]:
    # Traductions françaises des titres de section anglais (ex. « no flow » -> « absence de débit »).
    # Elles aident une question en français à retrouver un manuel en anglais.
    return json.loads((ROOT / "corpus" / "titres_fr.json").read_text(encoding="utf-8"))


def short_title(title: str) -> str:
    # Dernier niveau du titre, sans numéro, en minuscules : « CORRECTIVE > 2. NO FLOW » -> « no flow ».
    return re.sub(r"^\d+\.? ", "", title.split(" > ")[-1]).strip().lower()


def passage_text(e: Element, with_equipment: bool = False, with_french: bool = True) -> str:
    """Texte vu par les encodeurs (jamais affiché ni cité) : titre, sa traduction française, extrait.

    Le nom d'équipement n'est ajouté que si la recherche n'est pas déjà filtrée.
    """
    # Exemple de texte encodé : « no flow / absence de débit / pas de débit\n<texte de l'extrait> ».
    french = " / ".join(_french_titles().get(short_title(e.title), [])) if with_french else ""
    name = f"{TYPES[e.equipment_type].name} {e.brand or ''} | " if with_equipment else ""
    return f"{name}{e.title.split(' > ')[-1]}{' / ' + french if french else ''}\n{e.text}"


# EXEMPLE DE RRF : un passage 1er dans la liste A (poids 1) et 3e dans la liste B (poids 0,8) obtient
# 1/(60+1) + 0,8/(60+3) ≈ 0,0164 + 0,0127 = 0,0291. Un passage présent dans plusieurs listes monte donc en tête.
def rrf(rankings: list[list[str]], weights: list[float] | None = None, k: int = 60) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion pondérée."""
    # Chaque liste donne à un élément le score poids / (k + rang) ; les scores s'additionnent d'une liste à l'autre.
    # On fusionne ainsi des recherches dont les scores ne sont pas comparables (e5, CLIP...) en n'utilisant que
    # les rangs. k=60 est la valeur habituelle : elle atténue l'écart entre le 1er et le 2e rang.
    scores: dict[str, float] = {}
    for ranking, weight in zip(rankings, weights or [1.0] * len(rankings), strict=True):
        for rank, uid in enumerate(ranking, 1):
            scores[uid] = scores.get(uid, 0.0) + weight / (k + rank)
    # Tri par score décroissant (le signe « - » inverse l'ordre).
    return sorted(scores.items(), key=lambda item: -item[1])


class MultimodalRetriever(BaseRetriever):
    """Recherche limitée aux groupes autorisés de l'utilisateur."""
    # Composant LangChain standard : l'agent l'appelle avec retriever.invoke(question).
    # Les champs ci-dessous sont des paramètres du retriever, fixés par l'agent pour chaque question
    # (BaseRetriever est un modèle Pydantic : on écrit MultimodalRetriever(groups=..., photo=...)).
    groups: tuple[str, ...]                 # groupes d'accès de l'utilisateur
    equipment_type: str | None = None       # filtre sur le type d'appareil, si connu
    brand: str | None = None                # filtre sur la marque, si connue
    photo: bytes | None = None              # photo envoyée par l'utilisateur, recherchée par similarité d'image
    use_visual: bool = True                 # active la recherche CLIP dans les figures
    top_k: int = 5                          # nombre d'extraits renvoyés

    # Méthode appelée par LangChain quand on fait retriever.invoke(question).
    def _get_relevant_documents(self, query: str, *, run_manager: CallbackManagerForRetrieverRun | None = None
                                ) -> list[LCDocument]:
        s = get_settings()
        # La question demande-t-elle explicitement une figure (« montre-moi », « où se trouve ») ?
        figure_first = wants_figure(query)
        # Le type d'appareil est déjà un filtre : on retire son nom pour que la recherche porte sur le symptôme.
        if self.equipment_type:
            query = strip_equipment(query, self.equipment_type)
        # scope = filtres communs à toutes les recherches : droits, type d'appareil, marque.
        scope = (self.groups, self.equipment_type, self.brand)
        # Vecteur e5 de la question, calculé une seule fois et réutilisé pour les trois recherches texte.
        vector = encoders.embed_query(query)

        # Recherche texte avec les filtres communs ; ne garde que les identifiants, dans l'ordre.
        # Fonction locale : évite de répéter les mêmes paramètres pour chaque recherche texte.
        def text(limit: int, **kw) -> list[str]:
            return [u for u, _ in index.search("text", vector, *scope, limit, **kw)]

        # Une recherche par langue : sinon les passages français masquent les manuels anglais.
        rankings = [text(s.top_k_search, language="en", figure=False), text(8, language="fr", figure=False),
                    text(6, figure=True)]
        # Poids de chaque liste dans la fusion ; les figures comptent davantage si on en demande une.
        weights = [1.0, 0.8, 1.2 if figure_first else 0.5]
        if self.use_visual:
            # Recherche texte -> image : la question est projetée dans l'espace CLIP.
            rankings.append([u for u, _ in index.search("image", encoders.embed_visual_query(query), *scope, 6)])
            weights.append(0.4)       # CLIP seul distingue mal deux schémas du même appareil
            if self.photo:
                # Recherche image -> image : figures qui ressemblent à la photo de l'utilisateur.
                import io

                from PIL import Image
                photo = encoders.embed_images([Image.open(io.BytesIO(self.photo)).convert("RGB")])[0]
                rankings.append([u for u, _ in index.search("image", photo, *scope, 4)])
                weights.append(0.6)
        fused = rrf(rankings, weights)
        with session() as db:
            # Relit en base SQL le contenu complet des éléments trouvés (Qdrant ne renvoie que leurs identifiants).
            # « Element.uid.in_([...]) » = clause SQL « WHERE uid IN (...) ».
            rows = {e.uid: e for e in db.scalars(select(Element).where(Element.uid.in_([u for u, _ in fused])))}
        # Second contrôle d'accès, indépendant de l'index.
        # Un élément n'est gardé que s'il partage au moins un groupe avec l'utilisateur.
        candidates = [(rows[u], score) for u, score in fused
                      if u in rows and set(rows[u].groups) & set(self.groups)]
        if not candidates:
            return []
        # Le reranker relit chaque paire (question, passage) et reclasse la liste fusionnée.
        if encoders.reranker_version() != "none":
            # Texte enrichi (titre + traduction) donné au reranker, plus parlant que l'extrait brut.
            passages = [passage_text(e, with_equipment=not self.equipment_type) for e, _ in candidates]
            scores = encoders.rerank_scores(query, passages)
            # On remplace le score de fusion par le score du reranker, puis on trie par ce nouveau score.
            candidates = sorted(((e, sc) for (e, _), sc in zip(candidates, scores, strict=True)), key=lambda c: -c[1])
        # Rang de chaque élément dans la fusion, utilisé pour départager les figures.
        order = {u: i for i, (u, _) in enumerate(fused)}
        candidates = self._balance(candidates, figure_first, order)
        # Conversion en documents LangChain ; les métadonnées servent aux citations et à l'affichage.
        # page_content = le texte de l'extrait ; metadata = tout ce qu'il faut pour citer et afficher la source.
        return [LCDocument(page_content=e.text, metadata={
            "uid": e.uid, "document_id": e.document_id, "version": e.version, "page": e.page,
            "element_id": e.element_id, "kind": e.kind, "title": e.title, "equipment_type": e.equipment_type,
            "brand": e.brand, "image_key": e.image_key, "score": round(score, 4)})
            for e, score in candidates]

    def _balance(self, ranked: list, figure_first: bool, order: dict[str, int]) -> list:
        """Réserve des places aux figures si la question en demande ; sinon une seule au maximum."""
        figures = [c for c in ranked if c[0].kind == "figure"]
        others = [c for c in ranked if c[0].kind != "figure"]
        if figure_first:
            # Le reranker juge mal les étiquettes courtes d'un schéma : garder l'ordre de la fusion.
            # Marque connue : ses propres schémas passent avant les schémas génériques.
            figures.sort(key=lambda c: (self.brand is not None and c[0].brand != self.brand, order[c[0].uid]))
            quota = min(2, len(figures))
            return figures[:quota] + others[:self.top_k - quota]
        # Question sans demande visuelle : au plus une figure, pour laisser la place au texte.
        # id(c) : identifiant unique d'un objet Python en mémoire ; sert à reconnaître la figure retenue.
        keep = {id(c) for c in figures[:1]}
        return [c for c in ranked if c[0].kind != "figure" or id(c) in keep][:self.top_k]
