"""Métadonnées : SQLite en local, PostgreSQL en déploiement (même modèle SQLAlchemy)."""
from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import JSON, DateTime, Float, Integer, String, Text, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from medimaint.config import get_settings


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    username: Mapped[str] = mapped_column(String(64), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(32))
    groups: Mapped[list] = mapped_column(JSON)


class Document(Base):
    __tablename__ = "documents"
    document_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    title: Mapped[str] = mapped_column(String(250))
    type: Mapped[str] = mapped_column(String(60))
    version: Mapped[str] = mapped_column(String(20))
    sha256: Mapped[str] = mapped_column(String(64))
    pages: Mapped[int] = mapped_column(Integer)
    equipment_type: Mapped[str] = mapped_column(String(40))
    brand: Mapped[str | None] = mapped_column(String(60), nullable=True)
    language: Mapped[str] = mapped_column(String(5))
    publisher: Mapped[str] = mapped_column(String(120))
    licence: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(500))
    groups: Mapped[list] = mapped_column(JSON)
    file_key: Mapped[str] = mapped_column(String(250))


class Element(Base):
    __tablename__ = "elements"
    uid: Mapped[str] = mapped_column(String(200), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(120), index=True)
    version: Mapped[str] = mapped_column(String(20))
    page: Mapped[int] = mapped_column(Integer)
    element_id: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    equipment_type: Mapped[str] = mapped_column(String(40), index=True)
    brand: Mapped[str | None] = mapped_column(String(60), nullable=True)
    groups: Mapped[list] = mapped_column(JSON)
    image_key: Mapped[str | None] = mapped_column(String(250), nullable=True)


class Equipment(Base):
    __tablename__ = "equipment"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    equipment_type: Mapped[str] = mapped_column(String(40))
    brand: Mapped[str | None] = mapped_column(String(60), nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    family: Mapped[str] = mapped_column(String(80))
    group: Mapped[str] = mapped_column(String(40))


class Incident(Base):
    """Rapport public FDA MAUDE portant sur la même classe de dispositif."""
    __tablename__ = "incidents"
    report_number: Mapped[str] = mapped_column(String(60), primary_key=True)
    equipment_type: Mapped[str] = mapped_column(String(40), primary_key=True)
    date: Mapped[str] = mapped_column(String(10))
    device_brand: Mapped[str] = mapped_column(String(200))
    manufacturer: Mapped[str] = mapped_column(String(200))
    matched_brand: Mapped[str | None] = mapped_column(String(60), nullable=True)
    problems: Mapped[list] = mapped_column(JSON)
    narrative: Mapped[str] = mapped_column(Text)


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    equipment_id: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(String(250))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)


class Conversation(Base):
    """Questions et réponses chiffrées au repos, purgées après la durée de conservation."""
    __tablename__ = "conversations"
    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    payload: Mapped[str] = mapped_column(Text)


class Run(Base):
    """Métadonnées techniques d'une exécution ; aucun contenu brut."""
    __tablename__ = "runs"
    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    status: Mapped[str] = mapped_column(String(30))
    latency_s: Mapped[float] = mapped_column(Float, default=0)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    mcp_calls: Mapped[int] = mapped_column(Integer, default=0)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    has_photo: Mapped[int] = mapped_column(Integer, default=0)
    versions: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(String(120), nullable=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    username: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(40))
    target: Mapped[str] = mapped_column(String(200))
    allowed: Mapped[int] = mapped_column(Integer)


@lru_cache
def _factory():
    url = get_settings().db_url
    sqlite = url.startswith("sqlite")
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 15} if sqlite else {},
                           pool_pre_ping=not sqlite)
    if sqlite:
        @event.listens_for(engine, "connect")
        def _wal(conn, _):
            conn.execute("PRAGMA journal_mode=WAL")
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


def session():
    return _factory()()


def audit(username: str, action: str, target: str, allowed: bool) -> None:
    with session() as s:
        s.add(AuditEvent(username=username, action=action, target=target[:200], allowed=int(allowed)))
        s.commit()
