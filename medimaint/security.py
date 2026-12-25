"""Authentification, RBAC, chiffrement au repos et jetons d'approbation."""
# ============================================================================================
# RÔLE DU FICHIER
# Toute la sécurité « bas niveau » de MediMaint est ici, sans dépendre de FastAPI ni de l'agent :
#   - qui est l'utilisateur (Principal) et ce qu'il a le droit de voir (RBAC par groupes) ;
#   - mots de passe stockés sous forme d'empreinte (jamais en clair) ;
#   - jetons de connexion (JWT) ;
#   - jetons d'approbation de ticket, liés à une personne ET à un contenu précis ;
#   - chiffrement des photos et conversations stockées sur disque.
#
# VOCABULAIRE
#   - Authentification : prouver qui l'on est (mot de passe -> jeton).
#   - Autorisation / RBAC (« Role-Based Access Control ») : décider ce qu'une personne a le droit de faire.
#     Ici, chaque document et chaque équipement appartient à un ou plusieurs groupes (« respiratoire »,
#     « neonatalogie »...) ; un utilisateur n'y accède que s'il partage au moins un de ces groupes.
#   - Empreinte (« hash ») : résumé irréversible d'une donnée ; on ne peut pas retrouver la donnée à partir de lui.
# ============================================================================================
from __future__ import annotations

# hashlib : fonctions d'empreinte (sha256, scrypt) ; hmac : comparaison sûre de deux secrets.
import hashlib
import hmac
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

# PyJWT : création et vérification des JSON Web Tokens.
import jwt
from cryptography.fernet import Fernet, InvalidToken

from medimaint.config import get_settings

# Rôle qui voit tous les documents, la supervision et les corrigés réservés.
MANAGER = "responsable"


# Erreur levée pour tout refus d'accès ; l'API la transforme en réponse HTTP 403.
# Hériter de PermissionError permet aussi de la reconnaître comme une erreur de permission standard.
class AccessDenied(PermissionError):
    pass


# @dataclass : génère automatiquement le constructeur Principal(username, role, groups).
@dataclass(frozen=True)
class Principal:
    # Identité vérifiée d'un utilisateur, transmise à chaque couche (agent, recherche, serveur MCP).
    # « frozen » : elle ne peut pas être modifiée en cours de traitement.
    username: str
    role: str
    # tuple (et non list) : non modifiable, cohérent avec frozen=True.
    groups: tuple[str, ...]

    # Vrai pour le rôle « responsable ».
    @property
    def is_manager(self) -> bool:
        return self.role == MANAGER

    # « set(a) & set(b) » = intersection des deux ensembles ; bool(...) est vrai si elle n'est pas vide.
    # Exemple : groupes de l'utilisateur {"respiratoire"} et du document {"respiratoire", "responsables"} -> accès accordé.
    def can_access(self, groups) -> bool:
        # Accès accordé si l'utilisateur partage au moins un groupe avec la ressource (RBAC par groupe).
        return bool(set(self.groups) & set(groups))


def _secret(name: str) -> str:
    # Refuse de démarrer avec un secret vide ou trop court, plutôt que de signer avec une clé faible.
    value = getattr(get_settings(), name).get_secret_value()
    # 32 caractères au minimum : en dessous, la clé serait devinable par essais successifs.
    if len(value) < 32:
        raise RuntimeError(f"{name.upper()} absent ou trop court : lancer « uv run python -m scripts.setup ».")
    return value


# ---------------------------------------------------------------- mots de passe
def hash_password(password: str) -> str:
    # scrypt : fonction volontairement coûteuse en calcul et en mémoire, qui ralentit les attaques par force brute.
    # Un sel aléatoire par mot de passe empêche de comparer deux empreintes identiques.
    # os.urandom : octets aléatoires de qualité cryptographique (imprévisibles).
    salt = os.urandom(16)
    # n=2**14, r=8, p=1 : paramètres de coût de scrypt (temps et mémoire nécessaires pour un essai).
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    # Format stocké en base : « sel_en_hexadécimal$empreinte_en_hexadécimal ».
    return f"{salt.hex()}${digest.hex()}"


# Pour vérifier, on recalcule l'empreinte du mot de passe proposé avec le MÊME sel, puis on compare.
def verify_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    # Comparaison en temps constant : la durée ne révèle pas combien de caractères correspondent.
    return hmac.compare_digest(candidate.hex(), digest)


# ------------------------------------------------------------------ jetons d'accès
def issue_access_token(p: Principal, minutes: int | None = None) -> str:
    # JWT signé (HS256) contenant l'identité, le rôle et les groupes ; « aud » limite son usage à MediMaint.
    # Contenu du jeton : sub (« subject », le nom d'utilisateur), role, groups, exp (date d'expiration),
    # aud (« audience » : pour qui le jeton est valable). HS256 = signature HMAC avec SHA-256.
    exp = datetime.now(UTC) + timedelta(minutes=minutes or get_settings().jwt_minutes)
    return jwt.encode({"sub": p.username, "role": p.role, "groups": list(p.groups), "exp": exp, "aud": "medimaint"},
                      _secret("jwt_secret"), algorithm="HS256")


# Opération inverse : à partir du jeton reçu dans l'en-tête « Authorization: Bearer ... »,
# on retrouve l'identité de l'utilisateur, uniquement si le jeton est authentique et non expiré.
def read_access_token(token: str) -> Principal:
    # Vérifie la signature, l'expiration et l'audience ; un seul algorithme accepté (pas de jeton « none »).
    try:
        # algorithms=["HS256"] : on refuse tout autre algorithme, en particulier « none » (jeton non signé),
        # une attaque classique contre les JWT.
        data = jwt.decode(token, _secret("jwt_secret"), algorithms=["HS256"], audience="medimaint",
                          options={"require": ["exp", "sub"]})
    except jwt.PyJWTError as exc:
        raise AccessDenied("Jeton d'accès invalide ou expiré.") from exc
    # Le Principal reconstruit est la seule source de vérité sur l'identité dans tout le reste du traitement.
    return Principal(data["sub"], data["role"], tuple(data["groups"]))


# POURQUOI UN JETON D'APPROBATION ?
# L'agent prépare un brouillon de ticket, mais ne doit JAMAIS le créer seul (« human-in-the-loop »).
# Quand l'utilisateur clique « Approuver », l'API émet ce jeton signé. Le serveur MCP refuse de créer
# un ticket sans jeton valable, signé pour CET utilisateur et CE contenu exact.
# ------------------------------------------------- approbation liée au contenu exact
def ticket_digest(equipment_id: str, title: str, description: str) -> str:
    # Empreinte du contenu exact du ticket. Le séparateur \x1f (caractère de contrôle) empêche
    # qu'un déplacement de texte entre titre et description donne la même empreinte.
    # .strip() : les espaces au début et à la fin ne changent pas l'empreinte.
    payload = "\x1f".join((equipment_id, title.strip(), description.strip()))
    # sha256 -> 64 caractères hexadécimaux ; le moindre changement de texte change toute l'empreinte.
    return hashlib.sha256(payload.encode()).hexdigest()


def issue_approval_token(p: Principal, digest: str, idempotency_key: str | None = None) -> str:
    # Jeton d'approbation : lie l'utilisateur (sub) au contenu (digest), valable 10 minutes.
    # « jti » sert de clé d'idempotence : le même ticket ne peut être créé qu'une seule fois.
    # Clé de signature distincte de celle des sessions : un jeton de connexion ne peut pas servir d'approbation.
    return jwt.encode({"sub": p.username, "digest": digest, "jti": idempotency_key or uuid.uuid4().hex,
                       "exp": datetime.now(UTC) + timedelta(minutes=10), "aud": "ticket-approval"},
                      _secret("approval_secret"), algorithm="HS256")


# Appelé par le serveur MCP avant de créer un ticket : trois vérifications successives (signature/expiration,
# même utilisateur, même contenu). La moindre différence -> AccessDenied, et rien n'est créé.
def verify_approval_token(token: str, p: Principal, digest: str) -> str:
    """Renvoie la clé d'idempotence si l'approbation correspond à l'utilisateur ET au contenu."""
    try:
        data = jwt.decode(token, _secret("approval_secret"), algorithms=["HS256"], audience="ticket-approval",
                          options={"require": ["exp", "sub", "jti"]})
    except jwt.PyJWTError as exc:
        raise AccessDenied("Approbation humaine absente, invalide ou expirée.") from exc
    # Une approbation donnée par quelqu'un d'autre ne compte pas.
    if data["sub"] != p.username:
        raise AccessDenied("L'approbation appartient à un autre utilisateur.")
    # Le texte soumis doit être exactement celui qui a été approuvé.
    if not hmac.compare_digest(data["digest"], digest):
        raise AccessDenied("Le contenu du ticket a changé depuis son approbation.")
    # jti (« JWT ID ») : identifiant unique de l'approbation, utilisé comme clé d'idempotence en base.
    return data["jti"]


# « Au repos » = quand la donnée est stockée (disque, base), par opposition à « en transit » (réseau).
# Si quelqu'un copie le dossier data/, il ne peut pas lire les photos ni les conversations sans la clé DATA_KEY.
# ---------------------------------------------------------------- chiffrement au repos
# Fernet = AES-128 en mode CBC + HMAC-SHA256 : chiffre et authentifie (toute altération est détectée).
def encrypt(data: bytes) -> bytes:
    return Fernet(_secret("data_key")).encrypt(data)


# Déchiffre ; une donnée altérée ou chiffrée avec une autre clé est refusée.
def decrypt(data: bytes) -> bytes:
    try:
        return Fernet(_secret("data_key")).decrypt(data)
    except InvalidToken as exc:
        raise AccessDenied("Donnée chiffrée illisible avec la clé actuelle.") from exc
