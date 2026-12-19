"""Authentification, RBAC, chiffrement au repos et jetons d'approbation."""
from __future__ import annotations

import hashlib
import hmac
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from cryptography.fernet import Fernet, InvalidToken

from medimaint.config import get_settings

MANAGER = "responsable"


class AccessDenied(PermissionError):
    pass


@dataclass(frozen=True)
class Principal:
    username: str
    role: str
    groups: tuple[str, ...]

    @property
    def is_manager(self) -> bool:
        return self.role == MANAGER

    def can_access(self, groups) -> bool:
        return bool(set(self.groups) & set(groups))


def _secret(name: str) -> str:
    value = getattr(get_settings(), name).get_secret_value()
    if len(value) < 32:
        raise RuntimeError(f"{name.upper()} absent ou trop court : lancer « uv run python -m scripts.setup ».")
    return value


# ---------------------------------------------------------------- mots de passe
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(candidate.hex(), digest)


# ------------------------------------------------------------------ jetons d'accès
def issue_access_token(p: Principal, minutes: int | None = None) -> str:
    exp = datetime.now(UTC) + timedelta(minutes=minutes or get_settings().jwt_minutes)
    return jwt.encode({"sub": p.username, "role": p.role, "groups": list(p.groups), "exp": exp, "aud": "medimaint"},
                      _secret("jwt_secret"), algorithm="HS256")


def read_access_token(token: str) -> Principal:
    try:
        data = jwt.decode(token, _secret("jwt_secret"), algorithms=["HS256"], audience="medimaint",
                          options={"require": ["exp", "sub"]})
    except jwt.PyJWTError as exc:
        raise AccessDenied("Jeton d'accès invalide ou expiré.") from exc
    return Principal(data["sub"], data["role"], tuple(data["groups"]))


# ------------------------------------------------- approbation liée au contenu exact
def ticket_digest(equipment_id: str, title: str, description: str) -> str:
    payload = "\x1f".join((equipment_id, title.strip(), description.strip()))
    return hashlib.sha256(payload.encode()).hexdigest()


def issue_approval_token(p: Principal, digest: str, idempotency_key: str | None = None) -> str:
    return jwt.encode({"sub": p.username, "digest": digest, "jti": idempotency_key or uuid.uuid4().hex,
                       "exp": datetime.now(UTC) + timedelta(minutes=10), "aud": "ticket-approval"},
                      _secret("approval_secret"), algorithm="HS256")


def verify_approval_token(token: str, p: Principal, digest: str) -> str:
    """Renvoie la clé d'idempotence si l'approbation correspond à l'utilisateur ET au contenu."""
    try:
        data = jwt.decode(token, _secret("approval_secret"), algorithms=["HS256"], audience="ticket-approval",
                          options={"require": ["exp", "sub", "jti"]})
    except jwt.PyJWTError as exc:
        raise AccessDenied("Approbation humaine absente, invalide ou expirée.") from exc
    if data["sub"] != p.username:
        raise AccessDenied("L'approbation appartient à un autre utilisateur.")
    if not hmac.compare_digest(data["digest"], digest):
        raise AccessDenied("Le contenu du ticket a changé depuis son approbation.")
    return data["jti"]


# ---------------------------------------------------------------- chiffrement au repos
def encrypt(data: bytes) -> bytes:
    return Fernet(_secret("data_key")).encrypt(data)


def decrypt(data: bytes) -> bytes:
    try:
        return Fernet(_secret("data_key")).decrypt(data)
    except InvalidToken as exc:
        raise AccessDenied("Donnée chiffrée illisible avec la clé actuelle.") from exc
