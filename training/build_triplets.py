"""Triplets du reranker, dérivés des documents réels.

- requête : titre ou symptôme publié dans le manuel (anglais), et sa traduction (corpus/titres_fr.json) ;
- passage positif : la section correspondante, mot pour mot ;
- négatif difficile : le passage le plus proche selon l'index texte qui ne répond pas à la requête, en
  priorité le MÊME symptôme sur un AUTRE équipement.
Séparation par type d'équipement : aucun document n'est partagé entre entraînement, validation et test.

Usage : uv run python -m training.build_triplets   (API arrêtée)
"""
# ============================================================================================
# POURQUOI DES « TRIPLETS » ?
# Pour apprendre au reranker à mieux classer, on lui montre des exemples (question, BON passage, MAUVAIS passage)
# et on l'entraîne à donner un meilleur score au bon qu'au mauvais. C'est l'« apprentissage par paires ».
# Le plus instructif est un « négatif difficile » : un passage qui RESSEMBLE à la bonne réponse mais n'en est pas
# une (ex. « absence de débit » sur un aspirateur alors que la question porte sur un concentrateur).
#
# D'OÙ VIENNENT LES QUESTIONS ? (pas de données inventées)
# Les titres de section des manuels sont de vraies descriptions de pannes (« No flow », « Alarm sounds »...).
# Chaque titre, et ses traductions françaises (corpus/titres_fr.json), devient une question ; la section
# qui suit ce titre est la bonne réponse. Aucune question n'a été rédigée à la main pour l'entraînement.
#
# TROIS ENSEMBLES SÉPARÉS
#   - train      : sert à entraîner ;
#   - validation : sert à choisir la meilleure époque et à décider si on active le modèle ;
#   - test       : jamais utilisé pour décider, seulement pour mesurer honnêtement à la fin.
# La séparation se fait par TYPE d'appareil : le test porte sur des appareils que le modèle n'a jamais vus.
# ============================================================================================
from __future__ import annotations

import json

# random : tirages aléatoires (choix d'un gabarit, d'un négatif) ; Counter : comptage d'occurrences.
import random
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from corpus.equipment import TYPES
from medimaint.config import ROOT
from medimaint.db import Element, session
from medimaint.rag import encoders, index
from medimaint.rag.query import strip_equipment
from medimaint.rag.retriever import passage_text, short_title

HERE = Path(__file__).resolve().parent
# Découpage par type d'équipement : les types de validation et de test ne sont jamais vus à l'entraînement,
# ce qui mesure la capacité du modèle à se généraliser à de nouveaux appareils.
SPLITS = {"validation": {"flow_splitter", "haemoglobinometer"},
          "test": {"suction_pump", "pulse_oximeter", "radiant_warmer"}}
# Tous les groupes : les exemples sont construits sur l'ensemble du corpus, sans restriction d'accès.
ALL_GROUPS = ("respiratoire", "neonatalogie", "responsables")
# Gabarits de questions françaises : « symptôme, équipement », « équipement : symptôme »...
TEMPLATES = ("{t}, {e}", "{e} : {t}", "{t} ({e}) ?")


# Ensemble (train, validation ou test) auquel appartient un type d'équipement.
def split_of(equipment_type: str) -> str:
    # next(générateur, "train") : premier ensemble qui contient ce type, sinon « train » par défaut.
    return next((name for name, types in SPLITS.items() if equipment_type in types), "train")


def main() -> None:
    # Graine fixe : les mêmes triplets sont produits à chaque exécution (résultats reproductibles).
    rng = random.Random(7)
    french = json.loads((ROOT / "corpus" / "titres_fr.json").read_text(encoding="utf-8"))
    # meaning : titre anglais -> sa première traduction ; deux titres de même traduction sont considérés synonymes.
    meaning = {title: variants[0] for title, variants in french.items()}       # titres anglais synonymes
    with session() as db:
        # Sections des modules et des aide-mémoire seulement : ce sont les seuls documents à titres de section exploitables.
        rows = [e for e in db.scalars(select(Element).where(Element.kind == "section").order_by(Element.uid))
                if e.document_id.startswith(("module_", "aide_")) and len(e.text) >= 60]
    by_uid = {e.uid: e for e in rows}
    # seen évite deux triplets identiques (même question, même passage positif).
    triplets, seen = [], set()
    for e in rows:
        title = short_title(e.title)
        # Seules les sections dont le titre a une traduction française servent de réponse positive.
        if title not in french or not e.element_id.endswith(tuple("0123456789")):
            continue
        # Autres sections qui répondent aussi à la question (même symptôme, même appareil) : toutes comptent comme bonnes réponses.
        equivalents = [n.uid for n in rows if n.equipment_type == e.equipment_type and n.brand in (None, e.brand)
                       and meaning.get(short_title(n.title)) == meaning[title]]
        # Nom de l'appareil inséré dans les questions françaises, ex. « concentrateur d'oxygène airsep ».
        name = TYPES[e.equipment_type].name.lower() + (f" {e.brand}" if e.brand else "")
        # Requêtes : chaque traduction française du titre, plus le titre anglais d'origine.
        queries = [(rng.choice(TEMPLATES).format(t=v, e=name), "fr") for v in french[title]]
        queries.append((f"{title} ({e.equipment_type.replace('_', ' ')}{' ' + e.brand if e.brand else ''})", "en"))
        for n, (query, language) in enumerate(queries):
            # Comme en production : équipement connu -> nom retiré (filtre) ; inconnu -> nom conservé.
            # Une question sur deux nomme l'équipement, l'autre non : le modèle apprend les deux situations.
            named = (len(triplets) + n) % 2 == 0
            if not named:
                query = strip_equipment(query, e.equipment_type) if language == "fr" else title
            # Négatifs difficiles : passages proches selon l'index, mais qui ne répondent pas à la question.
            # On interroge l'index (le même que l'application) pour trouver les passages les plus proches de la question.
            hits = index.search("text", encoders.embed_query(query), ALL_GROUPS,
                                None if named else e.equipment_type, None, 40, figure=False)
            # same : même symptôme sur un autre appareil ; other : autre passage proche. Les bonnes réponses sont écartées.
            same, other = [], []
            for uid, _ in hits:
                n_ = by_uid.get(uid)
                if n_ is None or (n_.equipment_type == e.equipment_type
                                  and meaning.get(short_title(n_.title)) == meaning[title]):
                    continue        # hors périmètre, ou réponse également acceptable
                (same if meaning.get(short_title(n_.title)) == meaning[title] else other).append(n_)
            # Priorité au même symptôme sur un autre appareil (piège le plus instructif), sinon un autre passage proche.
            negatives = ([rng.choice(same[:4])] if same else []) + ([rng.choice(other[:3])] if other else [])
            if not negatives or (query, e.uid) in seen:
                continue
            seen.add((query, e.uid))
            # 60 % de négatifs « même symptôme, autre appareil » (les plus difficiles), 40 % d'autres passages proches.
            negative = negatives[0] if rng.random() < .6 else negatives[-1]
            # Un triplet = (question, passage positif, passage négatif), avec ses métadonnées.
            triplets.append({"split": split_of(e.equipment_type), "language": language, "named": named, "query": query,
                             "equipment_type": e.equipment_type, "brand": e.brand, "positive_uid": e.uid,
                             "negative_uid": negative.uid, "gold_uids": equivalents,
                             "positive": passage_text(e, named, False),
                             "negative": passage_text(negative, named, False)})
    # Écriture : un triplet JSON par ligne, puis un résumé (nombre par ensemble et par langue).
    path = HERE / "triplets.jsonl"
    path.write_text("\n".join(json.dumps(t, ensure_ascii=False) for t in triplets) + "\n", encoding="utf-8")
    print(len(triplets), "triplets", Counter(t["split"] for t in triplets), Counter(t["language"] for t in triplets))


if __name__ == "__main__":
    main()
