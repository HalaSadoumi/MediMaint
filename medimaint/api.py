"""API FastAPI : authentification, autorisation, assistant, documents et supervision.

Usage : uv run uvicorn medimaint.api:app --port 8010
"""
from __future__ import annotations

import io
import json
import logging
import statistics
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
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


def purge() -> None:
    """Applique la durée de conservation aux photos, conversations et points de reprise."""
    s = get_settings()
    limit = now() - timedelta(days=s.retention_days)
    get_store().purge("photos", s.retention_days * 86400)
    with session() as db:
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
        encoders.embed_query("préchauffage")
        encoders.embed_visual_query("préchauffage")
        encoders.rerank_scores("préchauffage", ["texte"])
        index.client()
        log.warning("Modèles chargés : MediMaint est prêt.")
    except Exception as exc:  # noqa: BLE001 (la première question signalera le problème)
        log.error("préchargement impossible : %s", exc)


# Au démarrage : purge des données expirées, puis préchargement des modèles en arrière-plan
# (l'API répond tout de suite, sans attendre la fin du chargement).
@asynccontextmanager
async def lifespan(_: FastAPI):
    purge()
    if get_settings().warm_up:
        threading.Thread(target=warm_up, daemon=True).start()
    yield


app = FastAPI(title="MediMaint AI", version="1.0.0", lifespan=lifespan)


# Tout refus d'accès non intercepté devient une réponse HTTP 403.
@app.exception_handler(AccessDenied)
async def _denied(_, exc: AccessDenied):
    return JSONResponse({"detail": str(exc)}, status_code=403)


# --------------------------------------------------------------- authentification
# Dépendance FastAPI : lit le jeton « Bearer », vérifie sa signature et relit les droits en base.
def current_user(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]
                 ) -> Principal:
    if credentials is None:
        raise HTTPException(401, "Authentification requise.")
    try:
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
class Login(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)


# Connexion : vérifie le mot de passe et renvoie un jeton de session (8 h) avec le profil.
@app.post("/auth/login")
def login(body: Login) -> dict:
    # Oublie les échecs de plus de 5 minutes, puis bloque après 5 échecs récents.
    attempts = _failures[body.username]
    while attempts and time.time() - attempts[0] > 300:
        attempts.popleft()
    if len(attempts) >= 5:
        raise HTTPException(429, "Trop de tentatives. Réessayez dans quelques minutes.")
    with session() as db:
        user = db.get(User, body.username)
    # Le mot de passe est vérifié même si le compte n'existe pas (voir _DUMMY_HASH).
    valid = verify_password(body.password, user.password_hash if user else _DUMMY_HASH) and user is not None
    audit(body.username, "login", "api", valid)
    if not valid:
        attempts.append(time.time())
        raise HTTPException(401, "Identifiant ou mot de passe incorrect.")
    attempts.clear()
    p = Principal(user.username, user.role, tuple(user.groups))
    return {"access_token": issue_access_token(p), "token_type": "bearer", "username": p.username,
            "full_name": user.full_name, "role": p.role, "groups": p.groups}


# --------------------------------------------------------------------- assistant
def prepare_photo(data: bytes) -> bytes:
    """Valide, réoriente, réduit et réencode : les métadonnées EXIF (dont GPS) sont supprimées."""
    s = get_settings()
    if len(data) > s.max_image_bytes:
        raise HTTPException(413, "Photo trop volumineuse (8 Mo maximum).")
    try:
        image = Image.open(io.BytesIO(data))
        if image.format not in {"JPEG", "PNG", "WEBP"}:
            raise ValueError("format")
        image = ImageOps.exif_transpose(image).convert("RGB")
    except Exception as exc:
        raise HTTPException(422, "Photo illisible. Formats acceptés : JPEG, PNG, WebP.") from exc
    # Réduction à 1024 px puis réencodage JPEG : moins de tokens envoyés au modèle, aucune métadonnée conservée.
    image.thumbnail((s.max_image_side, s.max_image_side))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88)
    return out.getvalue()


# Conversation chiffrée avant stockage (purgée après 30 jours).
def _save_conversation(user: Principal, result: dict, question: str) -> None:
    with session() as db:
        payload = encrypt(json.dumps({"question": question, "result": result}, ensure_ascii=False).encode()).decode()
        db.merge(Conversation(run_id=result["run_id"], username=user.username, payload=payload))
        db.commit()


# Contrôles communs à /ask et /ask/stream : longueur de la question, quota quotidien, photo.
def _prepare_request(user: Principal, question: str, photo: UploadFile | None) -> tuple[str, str, str | None]:
    s, question = get_settings(), question.strip()
    if not 3 <= len(question) <= s.max_question_chars:
        raise HTTPException(422, f"La question doit contenir de 3 à {s.max_question_chars} caractères.")
    with session() as db:
        # Nombre de demandes de cet utilisateur sur les dernières 24 h.
        used = db.scalar(select(func.count()).select_from(Run).where(
            Run.username == user.username, Run.created_at > now() - timedelta(days=1)))
    if used >= s.daily_requests_per_user:
        raise HTTPException(429, "Quota quotidien atteint pour cet utilisateur.")
    run_id, photo_key = uuid.uuid4().hex, None
    if photo is not None:
        data = prepare_photo(photo.file.read(s.max_image_bytes + 1))
        # La photo est chiffrée avant d'être écrite sur disque ou dans MinIO.
        photo_key = get_store().put(f"photos/{run_id}.bin", encrypt(data))
    return question, run_id, photo_key


# Version simple : renvoie la réponse complète en une fois (utilisée par l'évaluation et WhatsApp).
@app.post("/ask")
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
def ask_stream(user: UserDep, question: Annotated[str, Form()], equipment_id: Annotated[str | None, Form()] = None,
               photo: Annotated[UploadFile | None, File()] = None) -> StreamingResponse:
    """Même traitement que /ask, publié étape par étape (Server-Sent Events)."""
    question, run_id, photo_key = _prepare_request(user, question, photo)

    # Générateur SSE : chaque événement est une ligne « data: {json} » suivie d'une ligne vide.
    def events():
        try:
            for event in graph.ask_events(run_id, user.username, question, equipment_id or None, photo_key):
                if event["type"] == "result":
                    _save_conversation(user, event["result"], question)
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except index.IndexUnavailable as exc:
            yield f"data: {json.dumps({'type': 'error', 'detail': str(exc)}, ensure_ascii=False)}\n\n"
        except Exception as exc:  # noqa: BLE001 (la réponse HTTP est déjà commencée)
            log.error("run %s : %s", run_id, type(exc).__name__)
            detail = "Le traitement a échoué. Réessayez ou prévenez le responsable."
            yield f"data: {json.dumps({'type': 'error', 'detail': detail}, ensure_ascii=False)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# Décision humaine sur un ticket proposé : approuver (avec l'empreinte du contenu vu), rejeter ou modifier.
class Decision(BaseModel):
    action: Literal["approve", "reject", "edit"]
    content_sha256: str | None = None
    title: str = Field("", max_length=200)
    description: str = Field("", max_length=4000)


# Reprend le graphe en pause ; seul l'auteur de la demande peut décider (sinon 404, sans rien révéler).
@app.post("/runs/{run_id}/decision")
def decide(run_id: str, body: Decision, user: UserDep) -> dict:
    if body.action == "edit" and not (body.title.strip() and body.description.strip()):
        raise HTTPException(422, "Titre et description obligatoires.")
    try:
        result = graph.decide(run_id, user.username, body.model_dump())
    except PermissionError as exc:
        raise HTTPException(404, str(exc)) from exc
    with session() as db:
        row = db.get(Conversation, run_id)
    # La conversation sauvegardée est mise à jour avec le résultat de la décision.
    question = json.loads(decrypt(row.payload.encode()))["question"] if row else ""
    _save_conversation(user, result, question)
    return result


# Journal personnel : les 50 dernières conversations de l'utilisateur, déchiffrées à la lecture.
@app.get("/conversations")
def conversations(user: UserDep) -> list[dict]:
    with session() as db:
        rows = db.scalars(select(Conversation).where(Conversation.username == user.username)
                          .order_by(Conversation.created_at.desc()).limit(50)).all()
    return [{"run_id": r.run_id, "created_at": r.created_at.isoformat(), **json.loads(decrypt(r.payload.encode()))}
            for r in rows]


# ------------------------------------------------------------ équipements et MCP
# Parc visible par l'utilisateur : seulement les équipements de ses groupes.
@app.get("/equipment")
def equipment(user: UserDep) -> list[dict]:
    with session() as db:
        rows = db.scalars(select(Equipment).order_by(Equipment.family, Equipment.name)).all()
    return [{"id": e.id, "name": e.name, "type": e.equipment_type, "brand": e.brand, "family": e.family}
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
    return Response(get_store().get(_document(document_id, user).file_key), media_type="application/pdf")


# Rendu d'une page du PDF en image, pour afficher la source exacte d'une citation.
@app.get("/documents/{document_id}/pages/{page}")
def document_page(document_id: str, page: int, user: UserDep) -> Response:
    import pymupdf
    doc = _document(document_id, user)
    with pymupdf.open(stream=get_store().get(doc.file_key), filetype="pdf") as pdf:
        if not 1 <= page <= len(pdf):
            raise HTTPException(404, "Page inexistante.")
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
def stats(_: Annotated[Principal, Depends(manager)]) -> dict:
    with session() as db:
        runs = db.scalars(select(Run).order_by(Run.created_at.desc()).limit(500)).all()
        refused = db.scalars(select(AuditEvent).where(AuditEvent.allowed == 0)
                             .order_by(AuditEvent.at.desc()).limit(50)).all()
    latencies = sorted(r.latency_s for r in runs)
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
@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


# L'adresse racine renvoie vers l'interface web.
@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("/app/")


app.mount("/app", StaticFiles(directory=WEB, html=True), name="web")
