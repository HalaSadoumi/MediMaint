"""Stockage de fichiers : dossier local ou MinIO selon la configuration."""
from __future__ import annotations

import io
import time
from functools import lru_cache
from pathlib import Path

from medimaint.config import get_settings


class LocalStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Clé de fichier invalide.")
        return path

    def put(self, key: str, data: bytes) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def purge(self, prefix: str, max_age_s: float) -> int:
        folder, count = self._path(prefix), 0
        for path in folder.rglob("*") if folder.exists() else ():
            if path.is_file() and time.time() - path.stat().st_mtime > max_age_s:
                path.unlink()
                count += 1
        return count


class MinioStore:
    def __init__(self) -> None:
        from minio import Minio
        s = get_settings()
        self.bucket = s.minio_bucket
        self.client = Minio(s.minio_endpoint, access_key=s.minio_access_key,
                            secret_key=s.minio_secret_key.get_secret_value(), secure=False)
        if not self.client.bucket_exists(bucket_name=self.bucket):
            self.client.make_bucket(bucket_name=self.bucket)

    def put(self, key: str, data: bytes) -> str:
        self.client.put_object(bucket_name=self.bucket, object_name=key, data=io.BytesIO(data), length=len(data))
        return key

    def get(self, key: str) -> bytes:
        response = self.client.get_object(bucket_name=self.bucket, object_name=key)
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def purge(self, prefix: str, max_age_s: float) -> int:
        count = 0
        for obj in self.client.list_objects(bucket_name=self.bucket, prefix=prefix, recursive=True):
            if time.time() - obj.last_modified.timestamp() > max_age_s:
                self.client.remove_object(bucket_name=self.bucket, object_name=obj.object_name)
                count += 1
        return count


@lru_cache
def get_store() -> LocalStore | MinioStore:
    s = get_settings()
    return MinioStore() if s.minio_endpoint else LocalStore(s.data_dir / "objects")
