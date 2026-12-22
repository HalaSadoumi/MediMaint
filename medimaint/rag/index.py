"""Index Qdrant versionnés (texte et images) avec bascule et retour arrière."""
from __future__ import annotations

import atexit
import hashlib
import json
import uuid
from datetime import UTC, datetime
from functools import lru_cache

from qdrant_client import QdrantClient
from qdrant_client import models as q

from medimaint.config import get_settings

# Incrémenter l'une de ces versions force la reconstruction de l'index au prochain lancement d'ingestion.
EXTRACTION_VERSION = "x1"       # change -> nouvelle extraction
VECTOR_VERSION = "v3"           # change -> nouveaux vecteurs


class IndexUnavailable(RuntimeError):
    """Index absent ou verrouillé par un autre processus."""


@lru_cache
def client() -> QdrantClient:
    # Qdrant serveur si QDRANT_URL est fourni (Docker), sinon Qdrant embarqué dans un dossier local.
    s = get_settings()
    if s.qdrant_url:
        return QdrantClient(url=s.qdrant_url, timeout=30)
    try:
        # Le mode embarqué pose un verrou exclusif : un seul processus à la fois peut ouvrir l'index.
        local = QdrantClient(path=str(s.data_dir / "qdrant"))
        atexit.register(local.close)        # libère le verrou à la sortie du programme
        return local
    except RuntimeError as exc:
        raise IndexUnavailable("L'index est occupé par un autre processus (évaluation ou entraînement en cours). "
                               "Attendre sa fin, ou l'arrêter, puis réessayer.") from exc


def _pointer():
    # Fichier qui désigne la version d'index active, la précédente et l'historique des bascules.
    return get_settings().data_dir / "index_active.json"


# Contenu du pointeur (vide si aucun index n'a encore été construit).
def state() -> dict:
    return json.loads(_pointer().read_text(encoding="utf-8")) if _pointer().exists() else {}


# Version d'index utilisée par les recherches ; erreur claire si l'installation n'a pas été faite.
def active_version() -> str:
    version = state().get("active")
    if not version:
        raise IndexUnavailable("Aucun index actif : lancer « uv run python -m scripts.setup ».")
    return version


def activate(version: str) -> None:
    # Bascule vers une version : l'ancienne devient « previous », ce qui permet un retour arrière immédiat.
    current = state()
    history = [h for h in current.get("history", []) if h["version"] != version]
    history.append({"version": version, "at": datetime.now(UTC).isoformat(timespec="seconds")})
    previous = current.get("active") if current.get("active") != version else current.get("previous")
    _pointer().write_text(json.dumps({"active": version, "previous": previous, "history": history}, indent=1),
                          encoding="utf-8")


def rollback() -> str:
    # Revient à la version précédente, à condition que ses collections existent encore.
    previous = state().get("previous")
    if not previous or not client().collection_exists(f"text_{previous}"):
        raise RuntimeError("Aucune version d'index antérieure disponible.")
    activate(previous)
    return previous


def compute_version(document_hashes: list[str]) -> str:
    # Identifiant d'index déterministe : il change si un document, un modèle d'encodage ou une version change.
    # Mêmes entrées = même identifiant : l'ingestion sait alors qu'il n'y a rien à refaire.
    s = get_settings()
    seed = "|".join([EXTRACTION_VERSION, VECTOR_VERSION, s.embedding_model, s.clip_image_model, *sorted(document_hashes)])
    return hashlib.sha256(seed.encode()).hexdigest()[:10]


def create(version: str, text_dim: int, image_dim: int) -> None:
    # Deux collections par version : text_<v> (vecteurs e5) et image_<v> (vecteurs CLIP), en distance cosinus.
    for name, dim in ((f"text_{version}", text_dim), (f"image_{version}", image_dim)):
        if client().collection_exists(name):
            client().delete_collection(name)
        client().create_collection(name, vectors_config=q.VectorParams(size=dim, distance=q.Distance.COSINE))
        if get_settings().qdrant_url:
            # Index de champs (mode serveur seulement) : accélèrent les filtres d'accès et de type.
            for field in ("groups", "equipment_type", "brand", "language"):
                client().create_payload_index(name, field, q.PayloadSchemaType.KEYWORD)
            client().create_payload_index(name, "figure", q.PayloadSchemaType.BOOL)


def upsert(collection: str, uids: list[str], vectors, payloads: list[dict]) -> None:
    # Qdrant exige des identifiants UUID : on en dérive un, stable, de l'uid de l'élément.
    points = [q.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, uid)), vector=v.tolist(), payload=p)
              for uid, v, p in zip(uids, vectors, payloads, strict=True)]
    # Envoi par lots de 128 pour limiter la mémoire utilisée.
    for i in range(0, len(points), 128):
        client().upsert(collection, points[i:i + 128])


def search(kind: str, vector, groups: tuple[str, ...], equipment_type: str | None, brand: str | None,
           limit: int, *, language: str | None = None, figure: bool | None = None) -> list[tuple[str, float]]:
    """Le filtre d'accès est appliqué PAR Qdrant, avant toute récupération."""
    # Sans groupe, aucun accès : on ne cherche même pas.
    if not groups:
        return []
    # Toutes ces conditions doivent être vraies (« must ») ; la première est le contrôle d'accès.
    must: list = [q.FieldCondition(key="groups", match=q.MatchAny(any=list(groups)))]
    if equipment_type:
        must.append(q.FieldCondition(key="equipment_type", match=q.MatchValue(value=equipment_type)))
    if brand:                       # document générique ou document de cette marque
        must.append(q.FieldCondition(key="brand", match=q.MatchAny(any=["", brand])))
    if language:
        must.append(q.FieldCondition(key="language", match=q.MatchValue(value=language)))
    if figure is not None:
        must.append(q.FieldCondition(key="figure", match=q.MatchValue(value=figure)))
    hits = client().query_points(f"{kind}_{active_version()}", query=vector.tolist(), limit=limit,
                                 query_filter=q.Filter(must=must), with_payload=["uid"]).points
    # Renvoie des paires (uid de l'élément, score de similarité).
    return [(h.payload["uid"], h.score) for h in hits]
