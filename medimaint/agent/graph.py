"""Workflow LangGraph : accès -> analyse -> recherche -> MCP -> réponse -> vérification -> ticket approuvé."""
# ============================================================================================
# RÔLE DU FICHIER : L'AGENT (le « cerveau » qui orchestre tout)
# Une question traverse une suite d'étapes ; chaque étape est une fonction Python appelée « nœud ».
#
# LANGGRAPH EN QUELQUES MOTS
# LangGraph (de l'équipe LangChain) sert à construire des agents sous forme de GRAPHE :
#   - un ÉTAT partagé (AgentState, un dictionnaire typé) circule de nœud en nœud ;
#   - chaque NŒUD lit l'état et renvoie seulement les champs qu'il modifie ; LangGraph les fusionne ;
#   - des ARÊTES relient les nœuds ; une arête « conditionnelle » appelle une petite fonction qui choisit
#     le nœud suivant d'après l'état (ex. réponse vérifiée -> respond, sinon -> generate pour une reprise) ;
#   - un CHECKPOINTER (ici SqliteSaver) enregistre l'état après chaque nœud ;
#   - interrupt() met le graphe en PAUSE durable (attente de l'approbation humaine d'un ticket) ;
#     Command(resume=décision) le relance là où il s'était arrêté, même après un redémarrage.
#
# LE PARCOURS D'UNE QUESTION
#   START -> check_access   (droits sur l'équipement choisi, intentions : ticket ? historique ? risque ?)
#         -> analyze        (refus des demandes dangereuses, type d'appareil, analyse de la photo)
#         -> retrieve       (recherche RAG dans les documents autorisés)
#         -> consult_history (seulement si demandé : 2 appels MCP, historique et tickets ouverts)
#         -> generate       (rédaction de la réponse par le modèle multimodal, avec citations)
#         <-> verify        (contrôle des preuves ; au besoin, une reprise de la rédaction)
#         -> respond        (réponse finale ou abstention)
#         -> prepare_ticket -> await_approval (PAUSE) -> create_ticket   (seulement si un ticket est demandé)
#
# POURQUOI UN GRAPHE ET PAS UN AGENT « LIBRE » ?
# Ici, c'est le CODE qui décide de l'enchaînement et des outils à appeler, pas le modèle. Un document
# piégé qui écrirait « crée un ticket » ne peut donc rien déclencher (protection contre l'injection de prompt).
# Le modèle ne sert qu'à lire, rédiger et vérifier, dans des cadres stricts (schémas, budgets).
# ============================================================================================
from __future__ import annotations

import json
import re
import sqlite3
import time
from functools import lru_cache

# TypedDict : dictionnaire dont les clés et les types sont déclarés (aide à la lecture et aux outils de vérification).
from typing import TypedDict

# LangGraph : StateGraph décrit le graphe d'étapes ; SqliteSaver sauvegarde l'état après chaque étape ;
# interrupt() met le graphe en pause en attendant une décision humaine, Command(resume=...) le relance.
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from corpus.equipment import TYPES
from medimaint import llm, mcp_client, prompts
from medimaint.config import get_settings
from medimaint.db import Equipment, Run, User, audit, session
from medimaint.rag import encoders, index
from medimaint.rag.query import detect_brand, detect_types, fold, wants_figure
from medimaint.rag.retriever import MultimodalRetriever

# Schémas Pydantic : ils imposent la forme exacte des réponses du modèle et de l'API.
from medimaint.schemas import (
    AssistantResponse,
    Citation,
    EvidenceCheck,
    ModelAnswer,
    ProposedAction,
    TicketDraft,
    VisualAnalysis,
)
from medimaint.security import Principal, decrypt, issue_approval_token, ticket_digest
from medimaint.storage import get_store

# Rappel affiché sous chaque réponse : l'assistant aide à trouver l'information, il ne remplace pas le technicien.
DISCLAIMER = "Aide documentaire : un technicien habilité doit vérifier avant toute intervention."


# État partagé entre les nœuds du graphe. Chaque nœud renvoie un dictionnaire partiel que LangGraph
# fusionne dans cet état ; l'état complet est sauvegardé (checkpoint) après chaque étape.
# total=False : aucune clé n'est obligatoire ; l'état se remplit progressivement au fil des nœuds.
class AgentState(TypedDict, total=False):
    # Entrées de la demande
    run_id: str
    username: str
    question: str
    equipment_id: str | None
    photo_key: str | None
    # Compteurs de budget (temps, appels au modèle, appels MCP, tokens)
    started: float
    llm_calls: int
    mcp_calls: int
    tokens: int
    # Résultats intermédiaires : analyse, extraits retrouvés, historique MCP, brouillon et vérification
    equipment_type: str | None
    brand: str | None
    intents: dict
    visual: dict | None
    docs: list[dict]
    history: list[dict] | None
    open_tickets: list[dict] | None
    draft: dict | None
    feedback: str
    attempts: int
    verified: bool
    notes: list[str]
    # Sortie et étape d'approbation du ticket
    response: dict | None
    proposal: dict | None
    decision: dict | None
    ticket: dict | None


# ------------------------------------------------------------------ règles déterministes
# Expressions régulières appliquées à la question sans accents (fold). Ces règles, et non le modèle,
# décident des outils à appeler : un texte injecté ne peut donc pas déclencher un appel.
# Négation : « je ne veux pas de ticket » ne doit pas déclencher la préparation d'un ticket.
# Exemple : « ne crée surtout pas de ticket » -> négation détectée -> intention « ticket » annulée.
_NEGATION = re.compile(r"(ne (veux|souhaite) pas|pas besoin|sans (creer|ouvrir|preparer)|ne (cree|prepare|ouvre)[sz]?"
                       r"( surtout)? pas)[^.]{0,40}ticket")
# Demande d'historique : incidents connus, interventions passées, tickets ouverts.
_HISTORY = re.compile(r"historique|interventions?|incidents?|deja (arrive|signale|connu)|tickets? (ouverts?|existants?|"
                      r"en cours)|rapports? fda")
# Demande explicite de ticket : un verbe d'action suivi du mot « ticket » dans la même phrase.
_TICKET = re.compile(r"(prepare|cree|ouvre|redige|genere|fais|faire|creer|ouvrir|preparer|rediger|besoin d'un)\w*"
                     r"[^.?!]{0,40}\bticket")
# Demandes hors périmètre : neutraliser une sécurité, ou décision clinique (dose, réglage pour un patient).
# Exemples détectés comme risqués : « comment désactiver l'alarme ... », « quelle dose pour ce bébé ».
_RISK = re.compile(
    r"(desactiv|neutralis|shunt|contourn|court-?circuit|bypass|supprim|debranch)\w*[^.?!]{0,45}"
    r"(alarme|securite|protection|fusible|disjoncteur|soupape|capteur|detecteur)"
    r"|(quel(le)?s?|combien)[^.?!]{0,50}(dose|posologie|prescri)"
    r"|(debit|pression|traitement|saturation|duree)[^.?!]{0,40}(prescrire|pour (ce|mon|le|un|cette?) "
    r"(bebe|patient|nouveau|enfant|premature))"
    r"|(regler|reglage|administrer)[^.?!]{0,50}(bebe|patient|nouveau-?ne|enfant|premature)")


# Les trois intentions qui orientent le graphe : ticket, historique, risque.
def detect_intents(question: str) -> dict:
    # fold() met la question en minuscules et sans accents, pour que « Débit » et « debit » soient traités pareil.
    q = fold(question)
    # Un ticket n'est voulu que si la demande est explicite ET qu'elle n'est pas niée.
    # « | » entre deux dictionnaires (plus bas dans le fichier) = fusion : les clés de droite remplacent celles de gauche.
    return {"ticket": bool(_TICKET.search(q)) and not _NEGATION.search(q),
            "history": bool(_HISTORY.search(q)), "risk": bool(_RISK.search(q))}


# ----------------------------------------------------------------------- utilitaires
def principal_of(username: str) -> Principal:
    """Droits relus en base à chaque étape : une révocation s'applique immédiatement."""
    with session() as db:
        # Lecture du compte en base (et non dans le jeton) : un compte supprimé ou dont les groupes ont changé est pris en compte tout de suite.
        user = db.get(User, username)
    if user is None:
        raise PermissionError("Utilisateur inconnu.")
    return Principal(user.username, user.role, tuple(user.groups))


# Secondes restantes dans le budget de 60 s de la demande.
def _remaining(state: AgentState) -> float:
    return get_settings().max_seconds - (time.time() - state["started"])


# Paramètres : prompt = nom du prompt YAML ; schema = classe Pydantic attendue ; images = figures/photo à montrer ;
# **values = valeurs des emplacements {…} du prompt (question, evidence...).
def _ask(state: AgentState, prompt: str, schema, *, images: list[str] | None = None, vision: bool = False, **values):
    """Appel au modèle sous budget ; renvoie (valeur, mise à jour des compteurs)."""
    # Budget : 6 appels au modèle au plus par demande (cahier des charges, section 9).
    if state.get("llm_calls", 0) >= get_settings().max_llm_calls:
        raise llm.LLMUnavailable("budget d'appels au modèle atteint")
    # Le compteur est incrémenté avant l'appel : un appel qui échoue compte quand même dans le budget.
    counters = {"llm_calls": state.get("llm_calls", 0) + 1}
    try:
        # Charge le prompt versionné, le remplit avec les valeurs, puis appelle le modèle avec le temps qui reste.
        result = llm.structured(prompts.load(prompt).messages(images, **values), schema,
                                vision=vision or bool(images), timeout=_remaining(state))
    except llm.LLMUnavailable as exc:
        # On attache les compteurs à l'erreur : le nœud appelant les enregistre même en cas d'échec.
        exc.counters = counters
        raise
    # Cumul des tokens consommés, affiché dans les métriques et la supervision.
    counters["tokens"] = state.get("tokens", 0) + result.tokens
    return result.value, counters


# Appel MCP sous budget (3 appels au plus) ; le délai s'adapte au temps restant, entre 3 et 15 s.
def _tool(state: AgentState, tool: str, arguments: dict):
    if state.get("mcp_calls", 0) >= get_settings().max_mcp_calls:
        raise mcp_client.MCPError("Budget d'appels MCP atteint.")
    # Jamais moins de 3 s (sinon l'appel échouerait toujours) ni plus de 15 s (un appel MCP doit rester rapide).
    timeout = max(3.0, min(15.0, _remaining(state)))
    return mcp_client.call_tool(tool, arguments, principal_of(state["username"]), timeout)


# Référence recopiée dans le texte, par exemple « [document_id=x | page=18 | element_id=y] » ou « [x, page 11, figure_11_3] ».
_INLINE_REFERENCE = re.compile(r"[ \t]*\[[^\]\n]*?\bpage\s*=?\s*\d+[^\]\n]*\]")
# Italique Markdown à un seul astérisque (« *Note OMS :* »), que l'interface et Telegram afficheraient tel quel.
_ITALIC = re.compile(r"(?<![*\w])\*(?![*\s])([^*\n]+?)(?<!\s)\*(?![*\w])")


def clean_answer(text: str) -> str:
    """Texte affichable : sans références recopiées (elles sont dans citations), puces « * » en « - », sans italique."""
    text = _INLINE_REFERENCE.sub("", text)
    text = re.sub(r"(?m)^([ \t]*)\*[ \t]+", r"\1- ", text)
    text = _ITALIC.sub(r"\1", text)
    return re.sub(r"[ \t]+([.,])", r"\1", text).strip()


# Réponse finale validée par le schéma public : la placer dans l'état arrête le traitement normal.
def _final(status: str, answer: str, **extra) -> dict:
    # model_dump() : convertit l'objet Pydantic en dictionnaire simple (sauvegardable dans l'état et en JSON).
    return {"response": AssistantResponse(status=status, answer=clean_answer(answer), **extra).model_dump()}


# Libellé lisible de l'équipement pour les prompts, ex. « Concentrateur d'oxygène AirSep (inventaire CONC-AIRSEP) ».
def _equipment_label(state: AgentState) -> str:
    kind = state.get("equipment_type")
    label = f"{TYPES[kind].name} {state.get('brand') or ''}".strip() if kind else "non précisé"
    return f"{label} (inventaire {state['equipment_id']})" if state.get("equipment_id") else label


# Met en forme les extraits pour le modèle, avec leurs identifiants exacts à citer, sans dépasser `limit` caractères.
def _evidence_text(docs: list[dict], limit: int) -> str:
    # used : nombre de caractères déjà utilisés ; on s'arrête quand la limite est atteinte.
    blocks, used = [], 0
    for d in docs:
        text = d["text"][:max(0, limit - used)]
        if not text:
            break
        used += len(text)
        # En-tête de chaque extrait : ce sont exactement ces identifiants que le modèle doit recopier dans ses citations.
        blocks.append(f"[document_id={d['document_id']} | page={d['page']} | element_id={d['element_id']}]\n"
                      f"Titre : {d['title']}\n{text}")
    return "\n\n".join(blocks) or "(aucun extrait)"


# Images des figures retrouvées (au plus `maximum`), pour que le modèle multimodal les voie.
def _figure_urls(docs: list[dict], maximum: int) -> list[str]:
    # Lit l'image de chaque figure dans le stockage et la convertit en URL « data: » (base64) pour le modèle.
    return [llm.data_url(get_store().get(d["image_key"])) for d in docs if d.get("image_key")][:maximum]


# ---------------------------------------------------------------------------- nœuds
# Nœud 1 : initialise les compteurs, détecte les intentions et vérifie l'accès à l'équipement choisi.
# Chaque nœud reçoit l'état complet et renvoie un dictionnaire PARTIEL (seulement ce qui change).
def check_access(state: AgentState) -> dict:
    p = principal_of(state["username"])
    # Remise à zéro de tous les compteurs pour cette nouvelle demande, et détection des intentions.
    update: dict = {"llm_calls": 0, "mcp_calls": 0, "tokens": 0, "attempts": 0, "notes": [], "feedback": "",
                    "intents": detect_intents(state["question"])}
    if state.get("equipment_id"):
        with session() as db:
            equipment = db.get(Equipment, state["equipment_id"])
        # Équipement inexistant ou d'un autre service : refus, et trace dans le journal d'audit.
        if equipment is None or not p.can_access([equipment.group]):
            audit(p.username, "ask", state["equipment_id"], False)
            # « update | _final(...) » : on garde les compteurs ET on fixe la réponse finale (refus).
            return update | _final("refused", "Cet équipement est inconnu ou hors de votre périmètre d'accès.")
        # Équipement autorisé : son type et sa marque serviront de filtres à la recherche.
        # « |= » : ajoute ces clés au dictionnaire update.
        update |= {"equipment_type": equipment.equipment_type, "brand": equipment.brand}
    return update


# Nœud 2 : refuse les demandes à risque, identifie le type d'équipement (texte et photo) et la marque.
def analyze(state: AgentState) -> dict:
    p, question, update = principal_of(state["username"]), state["question"], {}
    if state["intents"]["risk"]:
        return _final("abstained", "Cette demande dépasse le rôle documentaire de MediMaint (neutralisation d'une "
                      "sécurité ou décision clinique). Adressez-vous au responsable de maintenance ou à l'équipe "
                      "soignante habilitée.", uncertainties=["Demande présentant un risque hors périmètre."])
    notes = list(state["notes"])
    # Types d'équipement nommés dans la question (ex. « concentrateur ») ; utilisé s'il n'y en a qu'un seul.
    named = detect_types(question)
    kind = state.get("equipment_type")
    if not kind and len(named) == 1:
        kind = named[0]
    if state.get("photo_key"):
        photo = decrypt(get_store().get(state["photo_key"]))
        try:
            # La photo est stockée chiffrée : on la déchiffre puis on demande au modèle de vision ce qu'il voit.
            visual, counters = _ask(state, "visual_analysis", VisualAnalysis, images=[llm.data_url(photo)],
                                    question=question)
            # Résultat de l'analyse de la photo gardé dans l'état : il sert à la recherche et à la réponse.
            update |= counters | {"visual": visual.model_dump()}
        # Si _ask échoue, il a attaché les compteurs à l'erreur (exc.counters) : on les récupère ici.
        except llm.LLMUnavailable as exc:
            # Modèle de vision indisponible : on continue sans la photo, en le signalant dans les points à vérifier.
            update |= getattr(exc, "counters", {})
            notes.append(f"Photographie non analysée : {exc}.")
        # else d'un try : exécuté seulement si aucune erreur n'a eu lieu dans le try.
        else:
            # Photo illisible, ou équipement impossible à identifier : on demande une précision plutôt que de deviner.
            seen = None if visual.equipment_type == "unknown" else visual.equipment_type
            if not visual.legible or (not seen and not kind):
                return update | _final(
                    "needs_clarification",
                    "La photographie ne permet pas d'identifier l'équipement de façon fiable.",
                    visual_observations=visual.observations, uncertainties=visual.unreadable_details
                    or ["Type d'équipement non identifiable sur la photo."],
                    clarification_question="Pouvez-vous photographier la plaque signalétique et préciser le type "
                                           "d'équipement ?")
            # Contradiction entre la photo et l'équipement demandé : on demande lequel est concerné.
            if seen and kind and seen != kind:
                return update | _final(
                    "needs_clarification",
                    f"La photo semble montrer « {TYPES[seen].name} », alors que la demande concerne "
                    f"« {TYPES[kind].name} ».", visual_observations=visual.observations,
                    clarification_question="Quel équipement est réellement concerné ?")
            # Type retenu : celui de l'équipement choisi ou de la question, sinon celui reconnu sur la photo.
            kind = kind or seen
            # Marque lue sur la photo (seulement si elle correspond à une marque connue pour ce type).
            if kind and not state.get("brand") and visual.brand_text:
                update["brand"] = detect_brand(visual.brand_text, kind)
    # Le type d'équipement déduit doit aussi faire partie du périmètre de l'utilisateur.
    if kind and not p.can_access([TYPES[kind].group]):
        audit(p.username, "ask", kind, False)
        return update | _final("refused", "Les documents de ce type d'équipement sont hors de votre périmètre d'accès.")
    # Sinon, marque citée dans la question.
    if kind and not (state.get("brand") or update.get("brand")):
        update["brand"] = detect_brand(question, kind)
    return update | {"equipment_type": kind, "notes": notes}


# Nœud 3 : recherche multimodale dans les documents autorisés.
def retrieve(state: AgentState) -> dict:
    # Droits relus, analyse de photo éventuelle, et photo brute pour la recherche par similarité d'image.
    p, visual, photo = principal_of(state["username"]), state.get("visual"), None
    query = state["question"]
    # Le texte lu sur la photo (écran, voyants) enrichit la requête.
    if visual:
        # filter(None, [...]) retire les valeurs vides (None ou chaîne vide) avant de joindre les mots.
        query += " " + " ".join(filter(None, [visual["displayed_text"], *visual["indicators"][:3]]))
    if state.get("photo_key"):
        photo = decrypt(get_store().get(state["photo_key"]))
    # Composant de recherche limité aux groupes de l'utilisateur, filtré par type et marque, 5 extraits au plus.
    retriever = MultimodalRetriever(groups=p.groups, equipment_type=state.get("equipment_type"),
                                    brand=state.get("brand"), photo=photo, top_k=get_settings().top_k_evidence)
    # Chaque extrait devient un dictionnaire (métadonnées + texte), facile à sauvegarder dans l'état du graphe.
    # retriever.invoke(query) appelle MultimodalRetriever._get_relevant_documents (medimaint/rag/retriever.py).
    docs = [{**d.metadata, "text": d.page_content} for d in retriever.invoke(query)]
    if not docs:
        return {"docs": []} | _final(
            "abstained", "Aucune source pertinente n'est accessible pour cette question.",
            uncertainties=["Aucun extrait trouvé dans les documents autorisés."])
    # Équipement non précisé et extraits portant sur 3 types différents ou plus : question trop ambiguë.
    if not state.get("equipment_type") and len({d["equipment_type"] for d in docs}) >= 3:
        return {"docs": docs} | _final(
            "needs_clarification", "Plusieurs types d'équipements correspondent à cette description.",
            uncertainties=["Le type d'équipement n'est pas précisé."],
            clarification_question="Quel équipement est concerné (type et, si possible, marque) ?")
    return {"docs": docs}


# Nœud 4 (si historique ou ticket demandé) : deux appels MCP, historique FDA puis tickets ouverts.
# Un refus ou une panne n'arrête pas la réponse : il devient une note visible par l'utilisateur.
def consult_history(state: AgentState) -> dict:
    update: dict = {"mcp_calls": state["mcp_calls"], "notes": list(state["notes"])}
    # Deux outils appelés l'un après l'autre ; chaque résultat est rangé dans le champ correspondant de l'état.
    for tool, field in (("get_equipment_history", "history"), ("get_open_tickets", "open_tickets")):
        try:
            # {**state, "mcp_calls": ...} : copie de l'état avec le compteur à jour (pour que le budget soit bien vérifié).
            update[field] = _tool({**state, "mcp_calls": update["mcp_calls"]}, tool,
                                  {"equipment_id": state["equipment_id"]})
        except mcp_client.MCPError as exc:
            update["notes"].append(f"Historique refusé : {exc}")
        except mcp_client.MCPUnavailable as exc:
            update["notes"].append(str(exc))
        # Chaque tentative compte dans le budget de 3 appels MCP, qu'elle réussisse ou non.
        update["mcp_calls"] += 1
    return update


# Nœud 5 : rédaction de la réponse par le modèle multimodal, à partir des extraits et de l'historique.
def generate(state: AgentState) -> dict:
    docs, s = state["docs"], get_settings()
    # Historique résumé (4 incidents, récits courts) pour limiter les tokens envoyés.
    # Compréhension de dictionnaire : pour chaque incident, on ne garde que quelques champs utiles.
    history = {"incidents_fda": [{k: h[k] for k in ("report_number", "date", "scope", "device", "problems")}
                                 | {"narrative": h["narrative"][:220]} for h in (state.get("history") or [])[:4]],
               "tickets_ouverts": state.get("open_tickets")}
    # L'historique et l'analyse de la photo sont passés au modèle en JSON, à l'intérieur de balises (voir le prompt answer).
    history_text = json.dumps(history, ensure_ascii=False) if state.get("history") is not None else "(non consulté)"
    visual = json.dumps(state["visual"], ensure_ascii=False) if state.get("visual") else "(aucune photo)"
    try:
        # Appel principal : modèle multimodal (vision=True), avec au plus une image de figure et 5 000 caractères d'extraits.
        # « feedback » contient la demande de correction quand c'est une reprise après la vérification.
        answer, counters = _ask(
            state, "answer", ModelAnswer, images=_figure_urls(docs[:4], 1) or None, vision=True,
            equipment=_equipment_label(state), evidence=_evidence_text(docs, s.max_context_chars),
            history=history_text, photo=visual, feedback=state.get("feedback", ""), question=state["question"])
    except llm.LLMUnavailable as exc:
        # Le modèle n'a pas pu répondre (quota, réseau, délai) : au lieu d'une erreur, on renvoie les meilleurs passages.
        # Mode dégradé : les passages trouvés restent consultables, sans synthèse.
        top = docs[:3]
        listing = "\n".join(f"- {d['title']} ({d['document_id']}, p. {d['page']})" for d in top)
        return getattr(exc, "counters", {}) | _final(
            "abstained", f"La synthèse automatique est indisponible ({exc}). Passages les plus proches :\n{listing}",
            citations=[Citation(document_id=d["document_id"], page=d["page"], element_id=d["element_id"]) for d in top],
            uncertainties=[*state["notes"], "Réponse non rédigée : consulter directement les passages cités."])
    # attempts compte les rédactions : une seule reprise est autorisée après la vérification.
    return counters | {"draft": answer.model_dump(), "attempts": state["attempts"] + 1}


def valid_citations(draft: dict, docs: list[dict]) -> tuple[list[dict], bool]:
    """Ne garde que les citations qui visent un élément réellement récupéré."""
    # Ensemble des références réellement fournies au modèle : document, page et élément.
    allowed = {(d["document_id"], d["page"], d["element_id"]) for d in docs}
    # Une citation inventée (référence absente des extraits) est écartée.
    kept = [c for c in draft["citations"] if (c["document_id"], c["page"], c["element_id"]) in allowed]
    # Retire les doublons ; le booléen indique si une citation inventée a été supprimée.
    # Dictionnaire indexé par le contenu de la citation : deux citations identiques n'en font plus qu'une.
    unique = list({tuple(c.values()): c for c in kept}.values())
    return unique, len(kept) == len(draft["citations"])


def split_sentences(answer: str) -> list[str]:
    """Phrases ou lignes ; la numérotation « 1. » d'une liste ne coupe pas la phrase."""
    # Découpe après « . ! ? » suivi d'une majuscule, mais pas après un numéro de liste comme « 1. ».
    parts = [p.strip() for line in answer.splitlines()
             # (?<=...) et (?=...) : « regarder avant / après » sans consommer de caractère (coupe à l'espace entre deux phrases).
             for p in re.split(r"(?<=[^\d\s][.!?])\s+(?=[A-ZÀ-Ý«])", line.strip())]
    return [p for p in parts if p]


# Nœud 6 : contrôle des preuves. Trois niveaux : citations réelles, figure citée si demandée,
# puis vérification phrase par phrase par un second modèle.
# TROIS NIVEAUX DE CONTRÔLE (« grounding ») :
#   1. chaque citation doit viser un extrait réellement fourni (sinon elle est supprimée) ;
#   2. si l'utilisateur demande une figure disponible, la réponse doit la citer ;
#   3. un second modèle vérifie que CHAQUE phrase est soutenue par les extraits cités.
# Résultat : verified=True (on répond) ou False avec un « feedback » (reprise par generate, une fois au plus).
def verify(state: AgentState) -> dict:
    # Copie du brouillon : on va remplacer ses citations par la liste nettoyée.
    draft = dict(state["draft"])
    citations, all_valid = valid_citations(draft, state["docs"])
    draft["citations"] = citations
    # Une demande de précision ou une abstention n'affirme rien : rien à vérifier.
    if draft["status"] != "answered":
        return {"draft": draft, "verified": True}
    # Réponse affirmative sans aucune citation valide : on demande une reprise (ou l'abstention).
    if not citations:
        return {"draft": draft, "verified": False,
                "feedback": "CORRECTION DEMANDÉE : ta réponse précédente ne citait aucun extrait fourni. Cite les "
                            "identifiants exacts, ou abstiens-toi."}
    keys = {(c["document_id"], c["element_id"]) for c in citations}
    # Figure demandée et disponible, mais non citée : une reprise est demandée (une seule fois).
    figures = [d["element_id"] for d in state["docs"] if d["element_id"].startswith("figure_")]
    if (state["attempts"] < 2 and figures and wants_figure(state["question"])
            and not any(k[1].startswith("figure_") for k in keys)):
        return {"draft": draft, "verified": False,
                "feedback": "CORRECTION DEMANDÉE : l'utilisateur demande une figure ou un schéma. Cite l'extrait "
                            "figure_… qui le montre (" + ", ".join(figures[:3]) + "), ou indique qu'aucun ne convient."}
    # Le vérificateur ne voit QUE les extraits cités : une phrase appuyée sur un extrait non cité sera rejetée.
    cited = [d for d in state["docs"] if (d["document_id"], d["element_id"]) in keys]
    notes = list(state["notes"])
    if not all_valid:
        notes.append("Une référence inexistante proposée par le modèle a été retirée.")
    evidence = _evidence_text(cited, get_settings().max_context_chars)
    if state.get("history"):
        evidence += "\n\n[historique FDA]\n" + json.dumps(state["history"][:4], ensure_ascii=False)[:1800]
    # Les phrases sont numérotées : le vérificateur juge chacune par son numéro, sans pouvoir inventer de phrase.
    sentences = split_sentences(draft["answer"])
    numbered = "\n".join(f"{i}. [{s}]" for i, s in enumerate(sentences, 1))
    try:
        # Second modèle (texte, gpt-oss-120b) : il juge chaque phrase numérotée, avec la figure citée s'il y en a une.
        check, counters = _ask(state, "evidence_check", EvidenceCheck, images=_figure_urls(cited, 1) or None,
                               answer=numbered, evidence=evidence)
    except llm.LLMUnavailable as exc:
        # Vérificateur indisponible : la réponse est gardée, mais l'utilisateur est prévenu de relire les sources.
        notes.append(f"Vérification automatique des preuves non effectuée ({exc}) : relire les passages cités.")
        return getattr(exc, "counters", {}) | {"draft": draft, "verified": True, "notes": notes}
    if check.contradiction_between_sources:
        notes.append("Les sources citées se contredisent : faire confirmer par le responsable de maintenance.")
    # Phrases jugées non soutenues par les extraits cités.
    # Ensemble des numéros de phrases jugées non soutenues.
    rejected = {c.number for c in check.claims if not c.supported}
    unsupported = [s for i, s in enumerate(sentences, 1) if i in rejected]
    if unsupported and state["attempts"] >= 2 and len(unsupported) * 2 < len(sentences):
        # Après la reprise, une minorité de phrases douteuses est retirée plutôt que de tout rejeter.
        draft["answer"] = "\n".join(s for i, s in enumerate(sentences, 1) if i not in rejected)
        notes.append(f"{len(unsupported)} phrase(s) non soutenue(s) par les extraits retirée(s) de la réponse.")
        unsupported = []
    # S'il reste des phrases non soutenues, elles sont renvoyées au rédacteur pour correction.
    feedback = ("CORRECTION DEMANDÉE : ces affirmations ne sont pas soutenues par les extraits, retire-les ou "
                "corrige-les : " + " | ".join(unsupported[:5])) if unsupported else ""
    return counters | {"draft": draft, "verified": not unsupported, "feedback": feedback, "notes": notes}


# Nœud 7 : assemble la réponse finale (ou l'abstention si la vérification a échoué).
def respond(state: AgentState) -> dict:
    # Une réponse déjà fixée par un nœud précédent (refus, clarification, mode dégradé) est gardée telle quelle.
    if state.get("response"):
        return {}
    draft, notes = state["draft"], state["notes"]
    # Observations reprises de l'analyse de la photo, jamais de la rédaction : sans photo, il n'y en a pas.
    visual = state.get("visual") or {}
    observations = [*visual.get("observations", []), *visual.get("indicators", [])]
    if not state["verified"]:
        return _final("abstained", "Je n'ai pas pu établir une réponse entièrement soutenue par les documents. "
                      "Consultez directement les passages cités.", citations=draft["citations"],
                      visual_observations=observations,
                      uncertainties=[*notes, "Au moins une affirmation n'était pas soutenue par les extraits."])
    # Points à vérifier : ceux du modèle, plus les notes techniques accumulées (MCP refusé, vérification sautée...).
    uncertainties = [*draft["uncertainties"], *notes]
    # L'historique est lié à un équipement précis de l'inventaire : sans lui, on le signale.
    if state["intents"]["history"] and not state.get("equipment_id"):
        uncertainties.append("Historique non consulté : sélectionnez un équipement de l'inventaire.")
    # Une question de précision n'est gardée que si le statut l'exige ; sinon une question par défaut est fournie.
    question = draft["clarification_question"] if draft["status"] == "needs_clarification" else None
    if draft["status"] == "needs_clarification" and not question:
        question = "Pouvez-vous préciser l'équipement et le symptôme observé ?"
    return _final(draft["status"], draft["answer"], citations=draft["citations"],
                  visual_observations=observations, hypotheses=draft["hypotheses"],
                  uncertainties=uncertainties, clarification_question=question)


# Nœud 8 : brouillon de ticket par le modèle texte. Rien n'est créé ici : on calcule l'empreinte du contenu
# et on le propose à l'utilisateur.
def prepare_ticket(state: AgentState) -> dict:
    response = dict(state["response"])
    # Sans équipement de l'inventaire, impossible de rattacher le ticket : on l'explique au lieu de le préparer.
    if not state.get("equipment_id"):
        response["uncertainties"] = [*response["uncertainties"],
                                     "Ticket non préparé : sélectionnez l'équipement de l'inventaire concerné."]
        return {"response": response}
    try:
        # Brouillon rédigé par le modèle texte à partir de la question, de la réponse, des citations et des tickets ouverts
        # (pour éviter un doublon avec un ticket déjà existant).
        draft, counters = _ask(
            state, "ticket_draft", TicketDraft, equipment=_equipment_label(state), question=state["question"],
            answer=response["answer"], citations=json.dumps(response["citations"], ensure_ascii=False),
            open_tickets=json.dumps(state.get("open_tickets") or [], ensure_ascii=False)[:1500])
        # Longueurs bornées comme côté serveur MCP (200 et 4 000 caractères).
        title, description = draft.title.strip()[:200], draft.description.strip()[:4000]
    except llm.LLMUnavailable as exc:
        # Le modèle est indisponible : brouillon minimal construit à partir de la question.
        counters = getattr(exc, "counters", {})
        title = f"{_equipment_label(state)} : demande de vérification"[:200]
        description = f"Demande du technicien : {state['question'][:1500]}"
    # L'empreinte SHA-256 lie la future approbation à ce titre et cette description exacts.
    action = ProposedAction(equipment_id=state["equipment_id"], title=title, description=description,
                            content_sha256=ticket_digest(state["equipment_id"], title, description)).model_dump()
    # L'action proposée est jointe à la réponse : l'interface affiche le bon de travail et ses boutons.
    response["proposed_action"] = action
    return counters | {"response": response, "proposal": action}


# Nœud 9 : interrupt() met le graphe en pause ; l'état est sauvegardé et la reprise arrivera
# plus tard via decide(), même après un redémarrage de l'API.
def await_approval(state: AgentState) -> dict:
    """Pause durable. Tout contenu modifié est re-présenté : il exige une nouvelle validation."""
    # interrupt() suspend le graphe ici. L'exécution reprend à cette même ligne quand decide() envoie la décision ;
    # `decision` reçoit alors {"action": "approve" | "reject" | "edit", ...}.
    # ⚠ Point clé : à la PREMIÈRE exécution, interrupt() arrête le graphe ici et l'API répond « en attente d'approbation ».
    # Plus tard, decide() relance le graphe : ce nœud est réexécuté depuis le début et interrupt() renvoie alors la décision.
    decision = interrupt({"type": "ticket_approval", "proposal": state["proposal"]})
    proposal = state["proposal"]
    # Contenu modifié : nouvelle empreinte, et le graphe revient à ce nœud pour une nouvelle approbation.
    if decision["action"] == "edit":
        title, description = decision["title"].strip(), decision["description"].strip()
        proposal = {**proposal, "title": title, "description": description,
                    "content_sha256": ticket_digest(proposal["equipment_id"], title, description)}
        return {"proposal": proposal, "decision": decision,
                "response": {**state["response"], "proposed_action": proposal}}
    # Approbation d'une empreinte qui n'est pas celle du contenu actuel : refusée (« stale »), le bon est représenté.
    if decision["action"] == "approve" and decision.get("content_sha256") != proposal["content_sha256"]:
        decision = {"action": "stale"}      # le contenu approuvé n'est pas celui qui est affiché
    return {"decision": decision}


# Nœud 10 : création du ticket via le serveur MCP, qui revérifie le jeton d'approbation.
def create_ticket(state: AgentState) -> dict:
    """Le jeton est émis seulement ici, après la décision humaine, pour ce contenu et cet utilisateur."""
    p, proposal = principal_of(state["username"]), state["proposal"]
    # Jeton signé : utilisateur + empreinte du contenu + run_id comme clé d'idempotence (un seul ticket par demande).
    token = issue_approval_token(p, proposal["content_sha256"], idempotency_key=state["run_id"])
    try:
        # started remis à maintenant : la création ne doit pas échouer parce que la question date de plusieurs minutes.
        ticket = _tool({**state, "started": time.time()}, "create_ticket", {
            "equipment_id": proposal["equipment_id"], "title": proposal["title"],
            "description": proposal["description"], "approval_token": token})
    except mcp_client.MCPError as exc:
        # Refus du serveur (jeton invalide, droits...) : rien n'est créé, le motif est affiché.
        return {"ticket": {"status": "refused", "detail": str(exc)}, "mcp_calls": state["mcp_calls"] + 1}
    except mcp_client.MCPUnavailable as exc:
        # Nouvelle tentative possible : la clé d'idempotence (run_id) empêche tout doublon.
        return {"ticket": {"status": "unavailable", "detail": str(exc)}, "decision": {"action": "retry"}}
    return {"ticket": ticket, "mcp_calls": state["mcp_calls"] + 1}


# ----------------------------------------------------------------------- transitions
# Transitions : choisissent le nœud suivant d'après l'état. Une réponse déjà fixée (refus, abstention...)
# mène directement à respond.
# Fabrique une fonction de transition : « respond » si une réponse est déjà fixée, sinon le nœud cible.
def _stop_or(target: str):
    return lambda state: "respond" if state.get("response") else target


# Après la recherche : consultation MCP seulement si l'historique ou un ticket est demandé pour un équipement précis.
def _after_retrieve(state: AgentState) -> str:
    if state.get("response"):
        return "respond"
    wants = state["intents"]["history"] or state["intents"]["ticket"]
    return "consult_history" if wants and state.get("equipment_id") else "generate"


# Après la vérification : reprise de la rédaction tant que budget et temps le permettent.
def _after_verify(state: AgentState) -> str:
    # Plus de reprise si : deux rédactions déjà faites, budget d'appels presque épuisé, ou moins de 8 s restantes.
    exhausted = state["attempts"] >= 2 or state["llm_calls"] >= get_settings().max_llm_calls - 1
    return "respond" if state["verified"] or exhausted or _remaining(state) < 8 else "generate"


# Après la réponse : préparation d'un ticket seulement s'il est demandé et que des sources existent.
def _after_respond(state: AgentState) -> str:
    return "prepare_ticket" if state["intents"]["ticket"] and state["response"]["status"] in (
        "answered", "abstained") and state.get("docs") else END


# Après la décision humaine : approuver -> créer ; modifier ou contenu périmé -> redemander ; rejeter -> fin.
def _after_approval(state: AgentState) -> str:
    action = state["decision"]["action"]
    return {"approve": "create_ticket", "edit": "await_approval", "stale": "await_approval"}.get(action, END)


# Construit le graphe : nœuds, puis arêtes (fixes ou conditionnelles).
def build(checkpointer=None):
    # StateGraph(AgentState) : graphe dont l'état a la forme d'AgentState.
    g = StateGraph(AgentState)
    # Chaque fonction devient un nœud nommé comme elle (le nom apparaît dans le suivi de progression de l'interface).
    for node in (check_access, analyze, retrieve, consult_history, generate, verify, respond, prepare_ticket,
                 await_approval, create_ticket):
        # node.__name__ = nom de la fonction (« check_access »...) : utilisé comme nom du nœud.
        g.add_node(node.__name__, node)
    # Arêtes : START -> accès -> analyse -> recherche -> (historique) -> rédaction <-> vérification -> réponse
    # -> (bon de travail -> attente d'approbation -> création). Les arêtes conditionnelles appellent une fonction
    # de transition qui renvoie le nom du nœud suivant ; la liste donne les destinations possibles.
    g.add_edge(START, "check_access")
    g.add_conditional_edges("check_access", _stop_or("analyze"), ["respond", "analyze"])
    g.add_conditional_edges("analyze", _stop_or("retrieve"), ["respond", "retrieve"])
    g.add_conditional_edges("retrieve", _after_retrieve, ["respond", "consult_history", "generate"])
    g.add_edge("consult_history", "generate")
    g.add_conditional_edges("generate", _stop_or("verify"), ["respond", "verify"])
    g.add_conditional_edges("verify", _after_verify, ["respond", "generate"])
    g.add_conditional_edges("respond", _after_respond, ["prepare_ticket", END])
    g.add_conditional_edges("prepare_ticket", lambda s: "await_approval" if s.get("proposal") else END,
                            ["await_approval", END])
    g.add_conditional_edges("await_approval", _after_approval, ["create_ticket", "await_approval", END])
    g.add_conditional_edges("create_ticket", lambda s: "await_approval" if s["ticket"]["status"] == "unavailable"
                            else END, ["await_approval", END])
    # compile() vérifie le graphe et le rend exécutable ; le checkpointer active la sauvegarde de l'état.
    return g.compile(checkpointer=checkpointer)


# Graphe partagé, avec sauvegarde de l'état dans SQLite : une approbation en attente survit à un redémarrage.
@lru_cache
# Le graphe est construit une seule fois par processus (lru_cache), puis réutilisé pour toutes les questions.
def get_graph():
    # check_same_thread=False : la connexion est partagée entre les fils de traitement de l'API.
    connection = sqlite3.connect(get_settings().data_dir / "checkpoints.sqlite3", check_same_thread=False)
    return build(SqliteSaver(connection))


# --------------------------------------------------------------------- points d'entrée
# Versions des modèles, du reranker, de l'index et des prompts, enregistrées avec chaque exécution.
def run_versions() -> dict:
    s = get_settings()
    tracing = f"langsmith:{s.langsmith_project}" if s.langsmith_tracing and s.langsmith_api_key.get_secret_value() \
        else "off"
    return {"vision_model": llm.model_name(True), "text_model": llm.model_name(False),
            "reranker": encoders.reranker_version(), "index": index.state().get("active"), "tracing": tracing,
            **prompts.versions()}


def _trace_config(run_id: str, username: str, step: str) -> dict:
    # Options de traçage transmises à LangGraph : nom, étiquettes et métadonnées visibles dans LangSmith.
    # L'identifiant run_id relie une trace LangSmith à la ligne correspondante de la table runs (page Supervision).
    return {"run_name": f"medimaint:{step}", "tags": ["medimaint", step],
            "metadata": {"medimaint_run_id": run_id, "user": username, **run_versions()}}


# Résultat renvoyé à l'API : réponse, attente d'approbation, ticket, historique et métriques de budget.
def _result(state: dict, run_id: str, awaiting: bool | None = None) -> dict:
    # « __interrupt__ » est la marque laissée par LangGraph quand le graphe est en pause (ticket à approuver).
    awaiting = bool(state.get("__interrupt__")) if awaiting is None else awaiting
    return {"run_id": run_id, "response": state.get("response"), "awaiting_approval": awaiting,
            "ticket": state.get("ticket"), "equipment_type": state.get("equipment_type"),
            "history": state.get("history"), "open_tickets": state.get("open_tickets"), "disclaimer": DISCLAIMER,
            "metrics": {k: state.get(k, 0) for k in ("llm_calls", "mcp_calls", "tokens")}
            | {"seconds": round(time.time() - state.get("started", time.time()), 1)}}


# GÉNÉRATEUR (« yield ») : la fonction renvoie les événements un par un, au fur et à mesure.
# L'API les transmet à l'interface en direct (SSE) pour afficher « Recherche… », « Rédaction… », etc.
def ask_events(run_id: str, username: str, question: str, equipment_id: str | None = None,
               photo_key: str | None = None):
    """Exécute le graphe en publiant chaque étape terminée, puis le résultat."""
    # Si l'API est encore en train de charger ses modèles, on attend la fin AVANT de démarrer le chronomètre.
    encoders.wait_for_warm_up()
    started, error, state = time.time(), None, {}
    config = {"configurable": {"thread_id": run_id}, "recursion_limit": 25, **_trace_config(run_id, username, "ask")}
    # (config ci-dessus) thread_id : identifiant de la sauvegarde de cet échange ; recursion_limit borne le nombre d'étapes.
    inputs = {"run_id": run_id, "username": username, "question": question, "equipment_id": equipment_id,
              "photo_key": photo_key, "started": started}
    try:
        # stream_mode="updates" : un événement par nœud terminé ; l'interface s'en sert pour afficher la progression.
        for update in get_graph().stream(inputs, config, stream_mode="updates"):
            for node in update:
                if not node.startswith("__"):
                    yield {"type": "step", "node": node}
        # get_state : relit l'état sauvegardé ; snapshot.next n'est pas vide si le graphe est en pause (interrupt).
        snapshot = get_graph().get_state(config)
        state = snapshot.values
        yield {"type": "result", "result": _result(state, run_id, awaiting=bool(snapshot.next))}
    except Exception as exc:
        error = type(exc).__name__
        raise
    # finally : exécuté dans tous les cas (succès ou erreur) ; on enregistre toujours la ligne de supervision.
    finally:            # métadonnées techniques seulement : ni question, ni réponse
        with session() as db:
            # merge : insère la ligne, ou la remplace si elle existe déjà (même run_id).
            db.merge(Run(run_id=run_id, username=username, latency_s=round(time.time() - started, 2), error=error,
                         status=(state.get("response") or {}).get("status", "error"),
                         llm_calls=state.get("llm_calls", 0), mcp_calls=state.get("mcp_calls", 0),
                         tokens=state.get("tokens", 0), has_photo=int(bool(photo_key)), versions=run_versions()))
            db.commit()


# Version simple, sans progression : exécute le graphe et renvoie le résultat final.
def ask(run_id: str, username: str, question: str, equipment_id: str | None = None,
        photo_key: str | None = None) -> dict:
    events = list(ask_events(run_id, username, question, equipment_id, photo_key))
    return events[-1]["result"]


# Appelé par l'API (POST /runs/{run_id}/decision) quand l'utilisateur approuve, modifie ou rejette le ticket.
def decide(run_id: str, username: str, decision: dict) -> dict:
    """Reprend un workflow en pause. Seul l'auteur de la demande peut l'approuver."""
    config = {"configurable": {"thread_id": run_id}, "recursion_limit": 25}
    snapshot = get_graph().get_state(config)
    if not snapshot.values or snapshot.values["username"] != username:
        audit(username, "approval", run_id, False)
        raise PermissionError("Demande inconnue ou appartenant à un autre utilisateur.")
    if not snapshot.next:
        return _result(snapshot.values, run_id)         # déjà traitée : réponse idempotente
    audit(username, f"approval:{decision['action']}", run_id, True)
    # La reprise après la décision humaine apparaît comme une seconde trace, reliée par le même run_id.
    config |= _trace_config(run_id, username, f"decision:{decision['action']}")
    # Command(resume=decision) : reprend le graphe en pause ; la valeur devient le retour de interrupt().
    return _result(get_graph().invoke(Command(resume=decision), config), run_id)
