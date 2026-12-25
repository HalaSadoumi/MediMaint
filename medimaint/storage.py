"""Stockage de fichiers : dossier local ou MinIO selon la configuration."""
# ============================================================================================
# RÔLE DU FICHIER
# Range les FICHIERS (PDF du corpus, images des figures, photos envoyées par les techniciens).
# La base de données ne garde qu'une « clé » (ex. « photos/amina/ab12.bin ») ; le contenu est ici.
#
# DEUX IMPLÉMENTATIONS, UNE SEULE INTERFACE
#   - LocalStore : un simple dossier sur le disque (data/objects). Mode par défaut, sur le PC.
#   - MinioStore : MinIO, un serveur de « stockage objet » compatible avec Amazon S3. Utilisé avec Docker.
# Les deux ont les mêmes méthodes put / get / purge : c'est le principe du polymorphisme
# (on peut remplacer l'un par l'autre sans changer le code qui les utilise).
# Les photos sont chiffrées AVANT d'arriver ici (security.encrypt) : le stockage ne voit que des octets illisibles.
# ============================================================================================
from __future__ import annotations

# io.BytesIO : fait passer des octets en mémoire pour un fichier (MinIO attend un flux).
import io
import time
from functools import lru_cache
from pathlib import Path

from medimaint.config import get_settings

# Les deux classes offrent la même interface (put, get, purge) : le reste du code ignore où vivent les fichiers.


class LocalStore:
    # Stockage dans un dossier local (mode par défaut, sans Docker).
    def __init__(self, root: Path) -> None:
        # resolve() : transforme le chemin en chemin absolu, sans « .. » ni lien symbolique.
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # Convertit une clé (« photos/amina/x.bin ») en chemin complet sur le disque.
    def _path(self, key: str) -> Path:
        # Protection contre la traversée de chemin : une clé comme « ../../.env » est refusée.
        path = (self.root / key).resolve()
        # Le chemin final doit rester À L'INTÉRIEUR du dossier racine ; sinon un attaquant pourrait lire ou
        # écrire n'importe quel fichier de la machine en fabriquant une clé avec « ../ ».
        if not path.is_relative_to(self.root):
            raise ValueError("Clé de fichier invalide.")
        return path

    def put(self, key: str, data: bytes) -> str:
        # Écrit le fichier (en créant ses dossiers) et renvoie sa clé, à enregistrer en base.
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def get(self, key: str) -> bytes:
        # Relit le contenu d'un fichier à partir de sa clé.
        return self._path(key).read_bytes()

    def purge(self, prefix: str, max_age_s: float) -> int:
        # Supprime les fichiers plus anciens que max_age_s sous un préfixe (rétention de 30 jours des photos).
        folder, count = self._path(prefix), 0
        # rglob("*") : parcourt récursivement tous les fichiers et sous-dossiers.
        for path in folder.rglob("*") if folder.exists() else ():
            # st_mtime = date de dernière modification du fichier, en secondes depuis 1970.
            if path.is_file() and time.time() - path.stat().st_mtime > max_age_s:
                path.unlink()
                count += 1
        return count


class MinioStore:
    # « Bucket » (seau) = l'équivalent d'un dossier racine dans le vocabulaire S3/MinIO.
    # Stockage objet compatible S3 (MinIO), utilisé dans Docker Compose.
    def __init__(self) -> None:
        # Import tardif : la bibliothèque n'est chargée que si MinIO est configuré.
        from minio import Minio
        s = get_settings()
        self.bucket = s.minio_bucket
        # secure=False : MinIO tourne sur le réseau interne de Docker, sans TLS.
        self.client = Minio(s.minio_endpoint, access_key=s.minio_access_key,
                            secret_key=s.minio_secret_key.get_secret_value(), secure=False)
        # Premier démarrage : le bucket est créé s'il n'existe pas encore.
        if not self.client.bucket_exists(bucket_name=self.bucket):
            self.client.make_bucket(bucket_name=self.bucket)

    def put(self, key: str, data: bytes) -> str:
        # Envoie l'objet dans le bucket ; la clé sert de nom d'objet.
        self.client.put_object(bucket_name=self.bucket, object_name=key, data=io.BytesIO(data), length=len(data))
        return key

    def get(self, key: str) -> bytes:
        # Télécharge l'objet depuis MinIO.
        response = self.client.get_object(bucket_name=self.bucket, object_name=key)
        try:
            return response.read()
        finally:
            # Libère la connexion HTTP pour qu'elle soit réutilisée.
            response.close()
            response.release_conn()

    def purge(self, prefix: str, max_age_s: float) -> int:
        # Même rétention que LocalStore : supprime les objets plus anciens que max_age_s.
        count = 0
        for obj in self.client.list_objects(bucket_name=self.bucket, prefix=prefix, recursive=True):
            if time.time() - obj.last_modified.timestamp() > max_age_s:
                self.client.remove_object(bucket_name=self.bucket, object_name=obj.object_name)
                count += 1
        return count


@lru_cache
# « LocalStore | MinioStore » : la fonction renvoie l'un ou l'autre selon la configuration.
def get_store() -> LocalStore | MinioStore:
    # MinIO si MINIO_ENDPOINT est renseigné, sinon le dossier data/objects. Une seule instance par processus.
    s = get_settings()
    return MinioStore() if s.minio_endpoint else LocalStore(s.data_dir / "objects")
