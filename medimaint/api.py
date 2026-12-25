"""API FastAPI : authentification, autorisation, assistant, documents et supervision.

Usage : uv run uvicorn medimaint.api:app --port 8010
"""
# ============================================================================================
# RÔLE DU FICHIER : LA PORTE D'ENTRÉE DE MEDIMAINT
# L'API HTTP que tout le monde appelle : l'interface web (web/app.js), le bot Telegram, les scripts
# d'évaluation. Elle ne contient pas l'intelligence (c'est l'agent, medimaint/agent/graph.py) : elle
# vérifie QUI demande, ce qu'il a le DROIT de demander, valide les entrées, puis délègue.
#
# FASTAPI EN QUELQUES MOTS
#   - « @app.get("/chemin") » / « @app.post("/chemin") » au-dessus d'une fonction = une ROUTE (une adresse).
#   - Les paramètres de la fonction sont lus automatiquement dans la requête (formulaire, JSON, URL),
#     et leurs types sont vérifiés (erreur 422 si un champ manque ou est invalide).
#   - « Depends(...) » = « injection de dépendance » : FastAPI appelle d'abord une fonction de contrôle
#     (ex. current_user, qui vérifie le jeton de connexion) et passe son résultat à la route.
#   - Une documentation interactive est générée automatiquement : http://127.0.0.1:8010/docs
#   - uvicorn est le serveur qui fait tourner l'application (voir start.ps1).
#
# CODES HTTP UTILISÉS
#   200 OK · 401 non connecté · 403 interdit · 404 introuvable (ou caché) · 413 trop volumineux ·
#   415 format non pris en charge · 422 entrée invalide · 429 quota atteint · 500 erreur · 503 service indisponible.
#
# PLAN DU FICHIER
#   démarrage (purge, préchargement) -> authentification -> assistant (/ask, /ask/stream) -> voix ->
#   décisions sur les tickets -> historique -> équipements (via MCP) -> documents -> supervision ->
#   en-têtes de sécurité et interface web.
# ============================================================================================
from __future__ import annotations

import io
import json
import logging

# statistics : médiane des temps de réponse (page Supervision).
import statistics
import threading
import time
import uuid

# defaultdict : dictionnaire qui crée une valeur par défaut pour une clé absente ; deque : file efficace aux deux bouts.
from collections import defaultdict, deque

# asynccontextmanager : sert à écrire la fonction lifespan (code exécuté au démarrage et à l'arrêt de l'API).
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

# Annotated[type, info] : ajoute une information (ex. « lu dans le formulaire ») à un type de paramètre.
from typing import Annotated, Literal

# FastAPI : framework web. Depends injecte des contrôles (connexion, rôle) avant chaque route ;
# Form et File lisent les formulaires envoyés par l'interface (question, photo, audio).
from fastapi import Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles

# PIL (Pillow) : ouverture, rotation et réduction des photos envoyées.
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

# delete, func, select : construction de requêtes SQL avec SQLAlchemy (func.count() = COUNT(*)).
from sqlalchemy import delete, func, select

from medimaint import llm, mcp_client
from medimaint.agent import graph
from medimaint.config import get_settings
from medimaint.db import (
    AuditEvent,
    Conversation,
    Document,
    Element,
    Equipment,
    Run,
    User,
    audit,
    now,
    session,
)
from medimaint.rag import encoders, index
from medimaint.security import (
    AccessDenied,
    Principal,
    decrypt,
    encrypt,
    hash_password,
    issue_access_token,
    read_access_token,
    verify_password,
)
from medimaint.storage import get_store

# Journal technique de l'API (jamais de question ni de réponse en clair, seulement des types d'erreur).
log = logging.getLogger("medimaint.api")
# L'URL des appels à Telegram contient le jeton du bot : httpx ne doit pas la journaliser.
logging.getLogger("httpx").setLevel(logging.WARNING)
# Refuse les images démesurées (protection contre les « bombes de décompression »).
Image.MAX_IMAGE_PIXELS = 40_000_000
# Horodatages des échecs de connexion récents, par identifiant (verrouillage après 5 échecs en 5 minutes).
_failures: dict[str, deque] = defaultdict(deque)
# Empreinte factice : un identifiant inconnu coûte le même temps de calcul qu'un vrai,
# ce qui empêche de deviner quels comptes existent en mesurant le temps de réponse.
_DUMMY_HASH = hash_password("compte-inexistant")


# Purge = suppression automatique des données personnelles trop anciennes (principe de minimisation, RGPD).
def purge() -> None:
    """Applique la durée de conservation aux photos, conversations et points de reprise."""
    s = get_settings()
    # Date limite : tout ce qui est plus ancien que 30 jours est supprimé.
    limit = now() - timedelta(days=s.retention_days)
    # Photos chiffrées supprimées du stockage (86 400 secondes = 1 jour).
    get_store().purge("photos", s.retention_days * 86400)
    with session() as db:
        # On note d'abord les identifiants à supprimer, pour effacer ensuite leurs états sauvegardés dans le graphe.
        old = list(db.scalars(select(Conversation.run_id).where(Conversation.created_at < limit)))
        db.execute(delete(Conversation).where(Conversation.created_at < limit))
        db.execute(delete(Run).where(Run.created_at < limit))
        db.commit()
    # Supprime aussi les états sauvegardés du graphe pour ces échanges.
    for run_id in old:
        graph.get_graph().checkpointer.delete_thread(run_id)


def warm_up() -> None:
    """Charge les modèles au démarrage : sinon la première question attend plus de 40 s."""
    try:
        # Un premier calcul factice force le chargement de chaque modèle en mémoire (texte, CLIP, reranker, index).
        # Pendant ce chargement, les questions reçues attendent avant de démarrer leur chronomètre
        # (encoders.wait_for_warm_up, appelé par le graphe).
        encoders.warm_up()
        index.client()
        log.warning("Modèles chargés : MediMaint est prêt.")
    except Exception as exc:  # noqa: BLE001 (la première question signalera le problème)
        log.error("préchargement impossible : %s", exc)


# Au démarrage : purge des données expirées, puis préchargement des modèles en arrière-plan
# (l'API répond tout de suite, sans attendre la fin du chargement).
# lifespan : FastAPI exécute le code avant « yield » au démarrage, et le code après « yield » à l'arrêt.
@asynccontextmanager
async def lifespan(_: FastAPI):
    purge()
    if get_settings().warm_up:
        # daemon=True : ce fil de préchargement ne retarde pas l'arrêt de l'API.
        # Thread = fil d'exécution parallèle : les modèles se chargent pendant que l'API répond déjà (ex. à /health).
        threading.Thread(target=warm_up, daemon=True).start()
    yield


# L'application web elle-même ; chaque fonction décorée par @app.get / @app.post ci-dessous est une route.
app = FastAPI(title="MediMaint AI", version="1.0.0", lifespan=lifespan)


# Tout refus d'accès non intercepté devient une réponse HTTP 403.
# Gestionnaire d'erreur global : évite de répéter try/except AccessDenied dans chaque route.
@app.exception_handler(AccessDenied)
async def _denied(_, exc: AccessDenied):
    return JSONResponse({"detail": str(exc)}, status_code=403)


# --------------------------------------------------------------- authentification
# Dépendance FastAPI : lit le jeton « Bearer », vérifie sa signature et relit les droits en base.
# HTTPBearer lit l'en-tête « Authorization: Bearer <jeton> » ; auto_error=False : on gère nous-mêmes l'absence.
def current_user(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]
                 ) -> Principal:
    # Aucun en-tête Authorization : la personne n'est pas connectée.
    if credentials is None:
        raise HTTPException(401, "Authentification requise.")
    try:
        # Signature et expiration du jeton vérifiées ; le nom d'utilisateur qu'il contient est ensuite relu en base.
        claimed = read_access_token(credentials.credentials)
        return graph.principal_of(claimed.username)         # droits relus en base
    except PermissionError as exc:
        raise HTTPException(401, "Session invalide ou expirée.") from exc


# Raccourci : un paramètre « user: UserDep » rend une route accessible aux seuls utilisateurs connectés.
UserDep = Annotated[Principal, Depends(current_user)]


# Dépendance réservée aux responsables (page Supervision).
def manager(user: UserDep) -> Principal:
    if not user.is_manager:
        audit(user.username, "admin", "stats", False)
        raise HTTPException(403, "Réservé aux responsables de maintenance.")
    return user


# Longueurs bornées : un corps de requête énorme est refusé avant tout calcul.
# Corps JSON attendu par /auth/login : {"username": "...", "password": "..."}.
class Login(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)


# Connexion : vérifie le mot de passe et renvoie un jeton de session (8 h) avec le profil.
# Exemple d'appel : POST /auth/login avec {"username": "amina", "password": "..."} -> {"access_token": "eyJ..."}.
# L'interface garde ce jeton et l'envoie ensuite dans l'en-tête Authorization de chaque requête.
@app.post("/auth/login")
def login(body: Login) -> dict:
    # Oublie les échecs de plus de 5 minutes, puis bloque après 5 échecs récents.
    attempts = _failures[body.username]
    # Oublie les échecs vieux de plus de 300 s (5 minutes).
    while attempts and time.time() - attempts[0] > 300:
        attempts.popleft()
    # 5 échecs récents : le compte est bloqué temporairement (protection contre la force brute).
    if len(attempts) >= 5:
        raise HTTPException(429, "Trop de tentatives. Réessayez dans quelques minutes.")
    with session() as db:
        user = db.get(User, body.username)
    # Le mot de passe est vérifié même si le compte n'existe pas (voir _DUMMY_HASH).
    valid = verify_password(body.password, user.password_hash if user else _DUMMY_HASH) and user is not None
    # Toute tentative de connexion, réussie ou non, est journalisée.
    audit(body.username, "login", "api", valid)
    if not valid:
        attempts.append(time.time())
        raise HTTPException(401, "Identifiant ou mot de passe incorrect.")
    # Connexion réussie : le compteur d'échecs repart de zéro.
    attempts.clear()
    p = Principal(user.username, user.role, tuple(user.groups))
    return {"access_token": issue_access_token(p), "token_type": "bearer", "username": p.username,
            "full_name": user.full_name, "role": p.role, "groups": p.groups}


# --------------------------------------------------------------------- assistant
def prepare_photo(data: bytes) -> bytes:
    # EXIF : informations cachées dans une photo (modèle d'appareil, date, parfois position GPS) : on les supprime.
    """Valide, réoriente, réduit et réencode : les métadonnées EXIF (dont GPS) sont supprimées."""
    s = get_settings()
    # Photo de plus de 8 Mo refusée avant même d'être décodée.
    if len(data) > s.max_image_bytes:
        raise HTTPException(413, "Photo trop volumineuse (8 Mo maximum).")
    try:
        # Ouverture de l'image en mémoire ; seuls JPEG, PNG et WebP sont acceptés.
        image = Image.open(io.BytesIO(data))
        if image.format not in {"JPEG", "PNG", "WEBP"}:
            raise ValueError("format")
        # Applique la rotation indiquée par l'appareil photo, puis passe en RGB (les métadonnées ne sont pas recopiées).
        image = ImageOps.exif_transpose(image).convert("RGB")
    except Exception as exc:
        raise HTTPException(422, "Photo illisible. Formats acceptés : JPEG, PNG, WebP.") from exc
    # Réduction à 1024 px puis réencodage JPEG : moins de tokens envoyés au modèle, aucune métadonnée conservée.
    image.thumbnail((s.max_image_side, s.max_image_side))
    # Réencodage en JPEG qualité 88 : fichier léger, sans aucune métadonnée (EXIF, GPS).
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88)
    return out.getvalue()


# Conversation chiffrée avant stockage (purgée après 30 jours).
# Canal d'où vient l'échange : page Assistant (texte) ou page Conversation (Maïa, à la voix).
# Chaque page affiche ainsi son propre historique.
Channel = Literal["assistant", "conversation"]


def _save_conversation(user: Principal, result: dict, question: str, channel: str = "assistant") -> None:
    with session() as db:
        # Question, résultat et canal sont sérialisés en JSON puis chiffrés avant d'être écrits en base :
        # le canal est rangé dans la partie chiffrée, aucune colonne n'est ajoutée à la base existante.
        payload = encrypt(json.dumps({"question": question, "result": result, "channel": channel},
                                     ensure_ascii=False).encode()).decode()
        db.merge(Conversation(run_id=result["run_id"], username=user.username, payload=payload))
        db.commit()


# Contrôles communs à /ask et /ask/stream : longueur de la question, quota quotidien, photo.
# Renvoie (question nettoyée, identifiant de l'échange, clé de la photo chiffrée ou None).
def _prepare_request(user: Principal, question: str, photo: UploadFile | None) -> tuple[str, str, str | None]:
    s, question = get_settings(), question.strip()
    # Question de 3 à 2 000 caractères : ni vide, ni démesurée.
    if not 3 <= len(question) <= s.max_question_chars:
        raise HTTPException(422, f"La question doit contenir de 3 à {s.max_question_chars} caractères.")
    with session() as db:
        # Nombre de demandes de cet utilisateur sur les dernières 24 h.
        used = db.scalar(select(func.count()).select_from(Run).where(
            Run.username == user.username, Run.created_at > now() - timedelta(days=1)))
    # Quota atteint : HTTP 429 (« trop de requêtes »).
    if used >= s.daily_requests_per_user:
        raise HTTPException(429, "Quota quotidien atteint pour cet utilisateur.")
    # Identifiant unique de cet échange : il relie la conversation, la sauvegarde du graphe, la trace et le ticket.
    run_id, photo_key = uuid.uuid4().hex, None
    if photo is not None:
        # On lit au plus 8 Mo + 1 octet : de quoi détecter une photo trop grosse sans tout charger en mémoire.
        data = prepare_photo(photo.file.read(s.max_image_bytes + 1))
        # La photo est chiffrée avant d'être écrite sur disque ou dans MinIO.
        photo_key = get_store().put(f"photos/{run_id}.bin", encrypt(data))
    return question, run_id, photo_key


# Version simple : renvoie la réponse complète en une fois (utilisée par l'évaluation et le bot Telegram).
@app.post("/ask")
# « user: UserDep » : connexion obligatoire. Form() : champ de formulaire. File() : fichier envoyé (photo).
def ask(user: UserDep, question: Annotated[str, Form()], equipment_id: Annotated[str | None, Form()] = None,
        photo: Annotated[UploadFile | None, File()] = None) -> dict:
    question, run_id, photo_key = _prepare_request(user, question, photo)
    try:
        # Un index verrouillé par un autre processus donne 503 (service momentanément indisponible).
        result = graph.ask(run_id, user.username, question, equipment_id or None, photo_key)
    except index.IndexUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        log.error("run %s : %s", run_id, type(exc).__name__)
        raise HTTPException(500, "Le traitement a échoué. Réessayez ou prévenez le responsable.") from exc
    _save_conversation(user, result, question)
    return result


@app.post("/ask/stream")
# Variante en « streaming » utilisée par l'interface web : le navigateur reçoit les étapes au fur et à mesure.
def ask_stream(user: UserDep, question: Annotated[str, Form()], equipment_id: Annotated[str | None, Form()] = None,
               photo: Annotated[UploadFile | None, File()] = None,
               channel: Annotated[Channel, Form()] = "assistant") -> StreamingResponse:
    # SSE (« Server-Sent Events ») : une réponse HTTP qui reste ouverte et dans laquelle le serveur écrit
    # des événements successifs. Plus simple qu'un WebSocket quand seul le serveur parle.
    """Même traitement que /ask, publié étape par étape (Server-Sent Events)."""
    question, run_id, photo_key = _prepare_request(user, question, photo)

    # Générateur SSE : chaque événement est une ligne « data: {json} » suivie d'une ligne vide.
    def events():
        try:
            # Chaque événement du graphe (étape terminée, puis résultat) est envoyé immédiatement au navigateur.
            for event in graph.ask_events(run_id, user.username, question, equipment_id or None, photo_key):
                # La conversation est enregistrée dès que le résultat est connu.
                if event["type"] == "result":
                    _save_conversation(user, event["result"], question, channel)
                # Format Server-Sent Events : « data: <json> » puis une ligne vide.
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except index.IndexUnavailable as exc:
            yield f"data: {json.dumps({'type': 'error', 'detail': str(exc)}, ensure_ascii=False)}\n\n"
        except Exception as exc:  # noqa: BLE001 (la réponse HTTP est déjà commencée)
            log.error("run %s : %s", run_id, type(exc).__name__)
            detail = "Le traitement a échoué. Réessayez ou prévenez le responsable."
            yield f"data: {json.dumps({'type': 'error', 'detail': detail}, ensure_ascii=False)}\n\n"

    # Réponse envoyée au fil de l'eau ; « no-cache » empêche un intermédiaire de la retenir.
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# --------------------------------------------------------------------- voix
@app.post("/voice/transcribe")
def voice_transcribe(user: UserDep, audio: Annotated[UploadFile, File()]) -> dict:
    """Transforme un enregistrement de la voix en texte ; la question part ensuite par /ask/stream comme du texte."""
    # Import tardif : le module voix (et la bibliothèque openai) n'est chargé que si cette route est utilisée.
    from medimaint import voice
    s = get_settings()
    # 1. Format accepté ? (le navigateur indique le type de l'enregistrement, ex. audio/webm;codecs=opus)
    extension = voice.extension_for(audio.content_type)
    if extension is None:
        raise HTTPException(415, "Format audio non pris en charge.")
    # 2. Taille bornée : on lit au plus max_audio_bytes + 1 octet pour détecter un fichier trop gros sans tout charger.
    data = audio.file.read(s.max_audio_bytes + 1)
    if len(data) > s.max_audio_bytes:
        raise HTTPException(413, "Enregistrement trop long.")
    if len(data) < 1000:            # moins d'un kilo-octet : clic involontaire, rien à transcrire
        raise HTTPException(422, "Enregistrement vide : maintenez le micro et parlez.")
    # 3. Quota quotidien propre à la voix, compté dans le journal d'audit.
    with session() as db:
        used = db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.username == user.username, AuditEvent.action == "voice",
            AuditEvent.at > now() - timedelta(days=1)))
    if used >= s.daily_voice_per_user:
        raise HTTPException(429, "Quota quotidien de reconnaissance vocale atteint.")
    # 4. Transcription en mémoire (l'audio n'est jamais enregistré) puis trace d'audit, sans le contenu.
    try:
        text = voice.transcribe(data, extension)
    except voice.VoiceUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    audit(user.username, "voice", f"{len(data)} octets", True)
    return {"text": text[:s.max_question_chars]}


# Décision humaine sur un ticket proposé : approuver (avec l'empreinte du contenu vu), rejeter ou modifier.
class Decision(BaseModel):
    # Corps JSON attendu par /runs/{run_id}/decision. Literal : seules ces trois actions sont acceptées.
    action: Literal["approve", "reject", "edit"]
    # Empreinte du contenu que l'utilisateur a VU : elle doit correspondre au brouillon en attente.
    content_sha256: str | None = None
    title: str = Field("", max_length=200)
    description: str = Field("", max_length=4000)


# Reprend le graphe en pause ; seul l'auteur de la demande peut décider (sinon 404, sans rien révéler).
# {run_id} dans le chemin : FastAPI le passe en paramètre run_id de la fonction.
@app.post("/runs/{run_id}/decision")
def decide(run_id: str, body: Decision, user: UserDep) -> dict:
    # Une modification doit garder un titre et une description non vides.
    if body.action == "edit" and not (body.title.strip() and body.description.strip()):
        raise HTTPException(422, "Titre et description obligatoires.")
    try:
        # Reprend le graphe en pause avec la décision ; il vérifie lui-même que l'utilisateur est l'auteur de la demande.
        result = graph.decide(run_id, user.username, body.model_dump())
    except PermissionError as exc:
        raise HTTPException(404, str(exc)) from exc
    with session() as db:
        row = db.get(Conversation, run_id)
    # La conversation sauvegardée est mise à jour avec le résultat de la décision, en gardant son canal.
    saved = json.loads(decrypt(row.payload.encode())) if row else {}
    _save_conversation(user, result, saved.get("question", ""), saved.get("channel", "assistant"))
    return result


# Journal personnel : les 50 dernières conversations de l'utilisateur, déchiffrées à la lecture.
# ?channel=conversation : seulement les échanges avec Maïa (historique de la page Conversation).
@app.get("/conversations")
# « channel: Channel | None = None » : paramètre facultatif lu dans l'URL (?channel=conversation).
def conversations(user: UserDep, channel: Channel | None = None) -> list[dict]:
    with session() as db:
        # Seules les conversations de l'utilisateur connecté sont lues : personne ne voit celles des autres.
        rows = db.scalars(select(Conversation).where(Conversation.username == user.username)
                          .order_by(Conversation.created_at.desc()).limit(300)).all()
    out = []
    for r in rows:
        data = json.loads(decrypt(r.payload.encode()))
        # setdefault : ajoute la clé seulement si elle est absente.
        data.setdefault("channel", "assistant")       # échanges enregistrés avant l'ajout du canal
        # Le canal est dans la partie chiffrée : le filtre se fait donc après déchiffrement.
        if channel is None or data["channel"] == channel:
            # **data : recopie toutes les clés de data (question, result, channel) dans le dictionnaire renvoyé.
            out.append({"run_id": r.run_id, "created_at": r.created_at.isoformat(), **data})
    return out[:50]


# Effacer son historique avec Maïa (ou tout son journal) : droit de l'utilisateur sur ses propres données.
@app.delete("/conversations")
def delete_conversations(user: UserDep, channel: Channel | None = None) -> dict:
    # On ne supprime QUE les conversations de l'utilisateur connecté (filtre sur username).
    with session() as db:
        rows = db.scalars(select(Conversation).where(Conversation.username == user.username)).all()
        doomed = [r for r in rows if channel is None
                  or json.loads(decrypt(r.payload.encode())).get("channel", "assistant") == channel]
        for r in doomed:
            db.delete(r)
        db.commit()
    audit(user.username, "delete_history", channel or "tout", True)
    return {"deleted": len(doomed)}


# ------------------------------------------------------------ équipements et MCP
# Parc visible par l'utilisateur : seulement les équipements de ses groupes.
@app.get("/equipment")
def equipment(user: UserDep) -> list[dict]:
    with session() as db:
        rows = db.scalars(select(Equipment).order_by(Equipment.family, Equipment.name)).all()
    return [{"id": e.id, "name": e.name, "type": e.equipment_type, "brand": e.brand, "family": e.family}
            # Filtre d'accès appliqué en Python, élément par élément.
            for e in rows if user.can_access([e.group])]


# L'interface passe par le même serveur MCP que l'agent : les droits sont vérifiés au même endroit.
def _mcp(tool: str, equipment_id: str, user: Principal) -> list[dict]:
    try:
        return mcp_client.call_tool(tool, {"equipment_id": equipment_id}, user)
    except mcp_client.MCPError as exc:
        raise HTTPException(403, str(exc)) from exc
    except mcp_client.MCPUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


# Historique FDA d'un équipement, pour la page Parc.
@app.get("/equipment/{equipment_id}/history")
def equipment_history(equipment_id: str, user: UserDep) -> list[dict]:
    return _mcp("get_equipment_history", equipment_id, user)


# Tickets ouverts d'un équipement, pour la page Parc.
@app.get("/equipment/{equipment_id}/tickets")
def equipment_tickets(equipment_id: str, user: UserDep) -> list[dict]:
    return _mcp("get_open_tickets", equipment_id, user)


# ------------------------------------------------- documents : contrôle à l'ouverture
# Contrôle d'accès à chaque ouverture de document, audité. 404 plutôt que 403 : ne pas révéler qu'il existe.
def _document(document_id: str, user: Principal) -> Document:
    with session() as db:
        doc = db.get(Document, document_id)
    # Accès accordé seulement si le document existe ET partage un groupe avec l'utilisateur.
    allowed = doc is not None and user.can_access(doc.groups)
    audit(user.username, "open_document", document_id, allowed)
    if not allowed:
        raise HTTPException(404, "Document inconnu ou non autorisé.")
    return doc


# Bibliothèque : seuls les documents des groupes de l'utilisateur sont listés.
@app.get("/documents")
def documents(user: UserDep) -> list[dict]:
    with session() as db:
        rows = db.scalars(select(Document).order_by(Document.title)).all()
    return [{"document_id": d.document_id, "title": d.title, "type": d.type, "version": d.version, "pages": d.pages,
             "equipment_type": d.equipment_type, "brand": d.brand, "language": d.language, "publisher": d.publisher,
             "licence": d.licence, "url": d.url} for d in rows if user.can_access(d.groups)]


# PDF complet, après contrôle d'accès.
@app.get("/documents/{document_id}/file")
def document_file(document_id: str, user: UserDep) -> Response:
    # Response(octets, media_type=...) : renvoie directement le contenu binaire du fichier au navigateur.
    return Response(get_store().get(_document(document_id, user).file_key), media_type="application/pdf")


# Rendu d'une page du PDF en image, pour afficher la source exacte d'une citation.
@app.get("/documents/{document_id}/pages/{page}")
def document_page(document_id: str, page: int, user: UserDep) -> Response:
    import pymupdf
    doc = _document(document_id, user)
    # Le PDF est ouvert en mémoire et la page demandée est rendue en image JPEG à 100 points par pouce.
    with pymupdf.open(stream=get_store().get(doc.file_key), filetype="pdf") as pdf:
        if not 1 <= page <= len(pdf):
            raise HTTPException(404, "Page inexistante.")
        # pdf[page - 1] : les pages sont numérotées à partir de 0 dans PyMuPDF, à partir de 1 pour l'utilisateur.
        return Response(pdf[page - 1].get_pixmap(dpi=100).tobytes("jpeg"), media_type="image/jpeg")


# Image d'une figure extraite (rendu enregistré à l'ingestion).
@app.get("/documents/{document_id}/elements/{element_id}/image")
def element_image(document_id: str, element_id: str, user: UserDep) -> Response:
    _document(document_id, user)
    with session() as db:
        e = db.scalar(select(Element).where(Element.document_id == document_id, Element.element_id == element_id))
    if e is None or not e.image_key:
        raise HTTPException(404, "Aucune image pour cet élément.")
    return Response(get_store().get(e.image_key), media_type="image/jpeg")


# Texte exact d'un extrait cité, affiché dans le tiroir des sources de l'interface.
@app.get("/documents/{document_id}/elements/{element_id}")
def document_element(document_id: str, element_id: str, user: UserDep) -> dict:
    doc = _document(document_id, user)
    with session() as db:
        e = db.scalar(select(Element).where(Element.document_id == document_id, Element.element_id == element_id))
    if e is None:
        raise HTTPException(404, "Élément inexistant.")
    return {"title": e.title, "text": e.text, "page": e.page, "kind": e.kind, "document_title": doc.title,
            "publisher": doc.publisher, "licence": doc.licence, "url": doc.url, "has_image": bool(e.image_key)}


# Profil de l'utilisateur connecté (nom, rôle, groupes), lu au démarrage de l'interface.
@app.get("/me")
def me(user: UserDep) -> dict:
    with session() as db:
        row = db.get(User, user.username)
    return {"username": user.username, "full_name": row.full_name, "role": user.role, "groups": user.groups}


# --------------------------------------------------------------------- supervision
# Point de contrôle sans authentification (Docker, start.ps1) : ne révèle aucune donnée.
@app.get("/health")
def health() -> dict:
    return {"status": "ok", "llm_provider": llm.provider(), "index_ready": bool(index.state().get("active")),
            "tracing": graph.run_versions()["tracing"]}


# Cache en mémoire du lien t.me (évite d'appeler Telegram à chaque affichage de l'interface).
_telegram_link: dict[str, str] = {}


def telegram_link() -> str | None:
    """Lien t.me du bot, obtenu une fois auprès de Telegram (getMe) puis gardé en mémoire."""
    token = get_settings().telegram_token.get_secret_value()
    if not token:
        return None
    if token not in _telegram_link:
        import httpx
        try:
            # Le jeton du bot reste côté serveur : seul le nom public du bot est transmis à l'interface.
            me = httpx.get(f"https://api.telegram.org/bot{token}/getMe", timeout=5).json()
            if me.get("ok") and me["result"].get("username"):
                _telegram_link[token] = f"https://t.me/{me['result']['username']}"
        except (httpx.HTTPError, ValueError):
            return None             # pas de mise en cache d'un échec : nouvel essai au prochain affichage
    return _telegram_link.get(token)


# Raccourcis vers les autres canaux (lien Telegram affiché dans l'interface s'il est configuré).
@app.get("/integrations")
def integrations(user: UserDep) -> dict:
    return {"telegram": telegram_link()}


# Supervision (responsables) : volumes, statuts, latences, consommation et derniers accès refusés.
@app.get("/stats")
# « _ » : le paramètre n'est pas utilisé dans la fonction ; Depends(manager) sert seulement à imposer le rôle.
def stats(_: Annotated[Principal, Depends(manager)]) -> dict:
    with session() as db:
        # Les 500 dernières exécutions et les 50 derniers refus d'accès servent à calculer les indicateurs.
        runs = db.scalars(select(Run).order_by(Run.created_at.desc()).limit(500)).all()
        refused = db.scalars(select(AuditEvent).where(AuditEvent.allowed == 0)
                             .order_by(AuditEvent.at.desc()).limit(50)).all()
    # Durées triées : la médiane est la valeur du milieu, le p95 celle sous laquelle se trouvent 95 % des demandes.
    latencies = sorted(r.latency_s for r in runs)
    # defaultdict(int) : un statut jamais vu commence à 0, ce qui permet d'écrire directement « += 1 ».
    by_status: dict[str, int] = defaultdict(int)
    for r in runs:
        by_status[r.status] += 1
    return {"runs": len(runs), "errors": sum(bool(r.error) for r in runs), "by_status": by_status,
            "latency_median_s": statistics.median(latencies) if latencies else None,
            # p95 : 95 % des demandes ont été traitées en moins de ce temps.
            "latency_p95_s": latencies[min(len(latencies) - 1, int(len(latencies) * .95))] if latencies else None,
            "llm_calls": sum(r.llm_calls for r in runs), "tokens": sum(r.tokens for r in runs),
            "versions": graph.run_versions(),
            "denied": [{"at": e.at.isoformat(), "user": e.username, "action": e.action, "target": e.target}
                       for e in refused]}


# ------------------------------------------------------------------ interface web
# Interface web statique (HTML, CSS, JavaScript sans dépendance externe), servie par l'API elle-même.
WEB = Path(__file__).resolve().parents[1] / "web"
# Content Security Policy : le navigateur n'exécute que les scripts et styles servis par MediMaint,
# et refuse d'afficher l'application dans un cadre (protection contre le clickjacking).
CSP = ("default-src 'self'; img-src 'self' blob: data:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


# En-têtes de sécurité ajoutés à toutes les réponses.
# Middleware : fonction exécutée autour de CHAQUE requête (avant et après la route).
@app.middleware("http")
async def security_headers(request, call_next):
    # La route traite d'abord la requête ; les en-têtes de sécurité sont ajoutés ensuite à sa réponse.
    response = await call_next(request)
    response.headers.setdefault("Content-Security-Policy", CSP)
    # nosniff : le navigateur ne devine pas le type d'un fichier (empêche d'exécuter une image comme un script).
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    # no-referrer : l'adresse de MediMaint n'est pas transmise quand on ouvre un lien externe (ex. Telegram).
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # Micro et caméra autorisés pour MediMaint seulement (mode conversation, photo) ; refusés aux pages tierces.
    response.headers.setdefault("Permissions-Policy", "microphone=(self), camera=(self), geolocation=()")
    return response


# L'adresse racine renvoie vers l'interface web.
@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("/app/")


# Les fichiers du dossier web/ sont servis sous /app/ (index.html par défaut).
# mount : sert un dossier entier de fichiers statiques ; html=True renvoie index.html pour « /app/ ».
app.mount("/app", StaticFiles(directory=WEB, html=True), name="web")
