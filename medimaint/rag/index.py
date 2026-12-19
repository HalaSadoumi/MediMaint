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

EXTRACTION_VERSION = "x1"       # change -> nouvelle extraction
VECTOR_VERSION = "v3"           # change -> nouveaux vecteurs


class IndexUnavailable(RuntimeError):
    """Index absent ou verrouillé par un autre processus."""


@lru_cache
def client() -> QdrantClient:
    s = get_settings()
    if s.qdrant_url:
        return QdrantClient(url=s.qdrant_url, timeout=30)
    try:
        local = QdrantClient(path=str(s.data_dir / "qdrant"))
        atexit.register(local.close)
        return local
    except RuntimeError as exc:
        raise IndexUnavailable("L'index est occupé par un autre processus (évaluation ou entraînement en cours). "
                               "Attendre sa fin, ou l'arrêter, puis réessayer.") from exc


def _pointer():
    return get_settings().data_dir / "index_active.json"


def state() -> dict:
    return json.loads(_pointer().read_text(encoding="utf-8")) if _pointer().exists() else {}


def active_version() -> str:
    version = state().get("active")
    if not version:
        raise IndexUnavailable("Aucun index actif : lancer « uv run python -m scripts.setup ».")
    return version


def activate(version: str) -> None:
    current = state()
    history = [h for h in current.get("history", []) if h["version"] != version]
    history.append({"version": version, "at": datetime.now(UTC).isoformat(timespec="seconds")})
    previous = current.get("active") if current.get("active") != version else current.get("previous")
    _pointer().write_text(json.dumps({"active": version, "previous": previous, "history": history}, indent=1),
                          encoding="utf-8")


def rollback() -> str:
    previous = state().get("previous")
    if not previous or not client().collection_exists(f"text_{previous}"):
        raise RuntimeError("Aucune version d'index antérieure disponible.")
    activate(previous)
    return previous


def compute_version(document_hashes: list[str]) -> str:
    s = get_settings()
    seed = "|".join([EXTRACTION_VERSION, VECTOR_VERSION, s.embedding_model, s.clip_image_model, *sorted(document_hashes)])
    return hashlib.sha256(seed.encode()).hexdigest()[:10]


def create(version: str, text_dim: int, image_dim: int) -> None:
    for name, dim in ((f"text_{version}", text_dim), (f"image_{version}", image_dim)):
        if client().collection_exists(name):
            client().delete_collection(name)
        client().create_collection(name, vectors_config=q.VectorParams(size=dim, distance=q.Distance.COSINE))
        if get_settings().qdrant_url:
            for field in ("groups", "equipment_type", "brand", "language"):
                client().create_payload_index(name, field, q.PayloadSchemaType.KEYWORD)
            client().create_payload_index(name, "figure", q.PayloadSchemaType.BOOL)


def upsert(collection: str, uids: list[str], vectors, payloads: list[dict]) -> None:
    points = [q.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, uid)), vector=v.tolist(), payload=p)
              for uid, v, p in zip(uids, vectors, payloads, strict=True)]
    for i in range(0, len(points), 128):
        client().upsert(collection, points[i:i + 128])


def search(kind: str, vector, groups: tuple[str, ...], equipment_type: str | None, brand: str | None,
           limit: int, *, language: str | None = None, figure: bool | None = None) -> list[tuple[str, float]]:
    """Le filtre d'accès est appliqué PAR Qdrant, avant toute récupération."""
    if not groups:
        return []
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
    return [(h.payload["uid"], h.score) for h in hits]
