"""Métadonnées : SQLite en local, PostgreSQL en déploiement (même modèle SQLAlchemy)."""
# ============================================================================================
# RÔLE DU FICHIER
# Décrit la base de données relationnelle (les « métadonnées ») : comptes, documents, passages indexés,
# équipements, incidents, tickets, conversations, exécutions et journal d'audit.
# Les vecteurs, eux, sont dans Qdrant (medimaint/rag/index.py) et les fichiers dans le stockage (storage.py).
#
# COMMENT ÇA MARCHE : SQLAlchemy (ORM)
# Un ORM (« Object-Relational Mapping ») fait correspondre une classe Python à une table SQL :
#   - chaque classe ci-dessous = une table (nom donné par __tablename__) ;
#   - chaque attribut « Mapped[...] = mapped_column(...) » = une colonne ;
#   - on manipule des objets Python (db.add(Ticket(...))) et SQLAlchemy écrit le SQL à notre place.
# Le même code fonctionne avec SQLite (un simple fichier, en local) et PostgreSQL (serveur, avec Docker) :
# seule l'adresse de connexion change (settings.db_url).
# ============================================================================================
from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache

# Types de colonnes : String(n) = texte court limité à n caractères, Text = texte long, JSON = liste/dictionnaire.
from sqlalchemy import JSON, DateTime, Float, Integer, String, Text, create_engine, event

# DeclarativeBase : classe mère des tables ; Mapped : annotation de type d'une colonne ; sessionmaker : fabrique de sessions.
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from medimaint.config import get_settings


def now() -> datetime:
    # Toutes les dates sont stockées en UTC, avec leur fuseau.
    return datetime.now(UTC)


# Classe mère commune : elle tient le registre de toutes les tables (Base.metadata).
class Base(DeclarativeBase):
    pass


class User(Base):
    # Comptes (fictifs pour la démonstration). Le mot de passe n'est jamais stocké, seulement son empreinte scrypt.
    __tablename__ = "users"
    # primary_key=True : clé primaire = identifiant unique de chaque ligne de la table.
    username: Mapped[str] = mapped_column(String(64), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(32))               # technicien ou responsable
    groups: Mapped[list] = mapped_column(JSON)                  # ex. ["respiratoire"]


class Document(Base):
    # Un PDF du corpus réel, avec sa provenance et sa licence (voir corpus/sources.json).
    __tablename__ = "documents"
    # Identifiant lisible du document, ex. « aide_oxygen_concentrator_airsep ».
    document_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    title: Mapped[str] = mapped_column(String(250))
    type: Mapped[str] = mapped_column(String(60))               # module, aide-mémoire, corrigé, spécification
    version: Mapped[str] = mapped_column(String(20))
    sha256: Mapped[str] = mapped_column(String(64))             # empreinte du fichier : détecte toute modification
    pages: Mapped[int] = mapped_column(Integer)
    equipment_type: Mapped[str] = mapped_column(String(40))
    brand: Mapped[str | None] = mapped_column(String(60), nullable=True)
    language: Mapped[str] = mapped_column(String(5))
    publisher: Mapped[str] = mapped_column(String(120))
    licence: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(500))
    groups: Mapped[list] = mapped_column(JSON)                  # groupes autorisés à lire ce document
    file_key: Mapped[str] = mapped_column(String(250))          # emplacement du PDF dans le stockage


class Element(Base):
    # Un morceau indexé d'un document : section de texte, tableau ou figure.
    # Les droits (groups) et le type d'équipement sont recopiés ici pour filtrer sans jointure.
    __tablename__ = "elements"
    # uid = identifiant unique global : document + version + élément (ex. « module_x:v1:section_3_6 »).
    uid: Mapped[str] = mapped_column(String(200), primary_key=True)
    # index=True : crée un index SQL sur la colonne, pour retrouver vite tous les passages d'un document.
    document_id: Mapped[str] = mapped_column(String(120), index=True)
    version: Mapped[str] = mapped_column(String(20))
    page: Mapped[int] = mapped_column(Integer)
    element_id: Mapped[str] = mapped_column(String(80))        # ex. section_3_6, figure_7_1 : cité par le modèle
    kind: Mapped[str] = mapped_column(String(20))               # section, table ou figure
    title: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    equipment_type: Mapped[str] = mapped_column(String(40), index=True)
    brand: Mapped[str | None] = mapped_column(String(60), nullable=True)
    groups: Mapped[list] = mapped_column(JSON)
    image_key: Mapped[str | None] = mapped_column(String(250), nullable=True)   # rendu de la figure, s'il y en a un


class Equipment(Base):
    # Inventaire fictif du parc (identifiants comme CONC-AIRSEP), rattaché à un groupe de service.
    __tablename__ = "equipment"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    equipment_type: Mapped[str] = mapped_column(String(40))
    brand: Mapped[str | None] = mapped_column(String(60), nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    family: Mapped[str] = mapped_column(String(80))
    group: Mapped[str] = mapped_column(String(40))


class Incident(Base):
    # MAUDE = base publique de la FDA (autorité sanitaire américaine) qui recense les incidents sur dispositifs médicaux.
    # Ces rapports réels servent d'« historique » pour l'outil MCP get_equipment_history.
    """Rapport public FDA MAUDE portant sur la même classe de dispositif."""
    # Clé primaire composée : un même rapport peut concerner plusieurs types d'équipement.
    __tablename__ = "incidents"
    report_number: Mapped[str] = mapped_column(String(60), primary_key=True)
    equipment_type: Mapped[str] = mapped_column(String(40), primary_key=True)
    date: Mapped[str] = mapped_column(String(10))
    device_brand: Mapped[str] = mapped_column(String(200))
    manufacturer: Mapped[str] = mapped_column(String(200))
    matched_brand: Mapped[str | None] = mapped_column(String(60), nullable=True)   # marque du parc reconnue
    problems: Mapped[list] = mapped_column(JSON)
    narrative: Mapped[str] = mapped_column(Text)


class Ticket(Base):
    # Ticket de maintenance créé par le serveur MCP après approbation humaine.
    __tablename__ = "tickets"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    equipment_id: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(String(250))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # Contrainte d'unicité : la base elle-même empêche de créer deux fois le même ticket.
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)


class Conversation(Base):
    """Questions et réponses chiffrées au repos, purgées après la durée de conservation."""
    # Le contenu n'est jamais en clair : question, réponse, sources et canal (assistant / conversation vocale)
    # sont rassemblés en JSON puis chiffrés (security.encrypt) avant d'être écrits dans « payload ».
    __tablename__ = "conversations"
    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    payload: Mapped[str] = mapped_column(Text)                  # JSON chiffré avec Fernet


class Run(Base):
    """Métadonnées techniques d'une exécution ; aucun contenu brut."""
    # Sert à la supervision (latence, appels, tokens) sans conserver la question ni la réponse en clair.
    __tablename__ = "runs"
    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # ex. answered, abstained, needs_clarification, access_denied, awaiting_approval...
    status: Mapped[str] = mapped_column(String(30))
    latency_s: Mapped[float] = mapped_column(Float, default=0)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    mcp_calls: Mapped[int] = mapped_column(Integer, default=0)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    # 0 ou 1 (SQLite n'a pas de vrai type booléen)
    has_photo: Mapped[int] = mapped_column(Integer, default=0)
    versions: Mapped[dict] = mapped_column(JSON, default=dict)  # versions des prompts, de l'index et du reranker
    error: Mapped[str | None] = mapped_column(String(120), nullable=True)


class AuditEvent(Base):
    # Journal d'audit : qui a tenté quoi, sur quelle ressource, et si c'était autorisé.
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    username: Mapped[str] = mapped_column(String(64))
    # ex. ask, read_document, create_ticket, voice, delete_history
    action: Mapped[str] = mapped_column(String(40))
    # ressource visée : identifiant de document, d'équipement...
    target: Mapped[str] = mapped_column(String(200))
    # 1 = autorisé, 0 = refusé (les refus sont affichés dans la page Supervision)
    allowed: Mapped[int] = mapped_column(Integer)


# lru_cache : un seul moteur de base par processus (créer une connexion est coûteux).
@lru_cache
def _factory():
    # Crée le moteur et les tables une seule fois par processus.
    url = get_settings().db_url
    sqlite = url.startswith("sqlite")
    # SQLite : autorise l'accès depuis plusieurs fils et attend 15 s si la base est verrouillée.
    # PostgreSQL : vérifie que la connexion est vivante avant de la réutiliser.
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 15} if sqlite else {},
                           pool_pre_ping=not sqlite)
    if sqlite:
        # Mode WAL : lectures et écriture simultanées (l'API, le serveur MCP et l'évaluation partagent la base).
        @event.listens_for(engine, "connect")
        def _wal(conn, _):
            conn.execute("PRAGMA journal_mode=WAL")
    # create_all : crée les tables qui n'existent pas encore (ne modifie ni ne supprime les tables existantes).
    Base.metadata.create_all(engine)
    # expire_on_commit=False : les objets restent lisibles après la validation (commit) de la session.
    return sessionmaker(engine, expire_on_commit=False)


# Une « session » = une conversation avec la base : on y lit et ajoute des objets, puis on valide avec commit().
# Le « with » ferme automatiquement la session à la fin du bloc, même en cas d'erreur.
def session():
    # Usage : « with session() as db: ... »
    return _factory()()


# Fonction utilitaire appelée partout où une décision d'accès est prise (API, agent, serveur MCP).
def audit(username: str, action: str, target: str, allowed: bool) -> None:
    # Enregistre une tentative d'accès, acceptée ou refusée.
    with session() as s:
        # target[:200] : la colonne fait 200 caractères au plus ; on tronque plutôt que de provoquer une erreur.
        s.add(AuditEvent(username=username, action=action, target=target[:200], allowed=int(allowed)))
        s.commit()
