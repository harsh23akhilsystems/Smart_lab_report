"""Encrypted file storage (Fernet). Local disk in development, S3-compatible in production.

Files are encrypted before they touch disk or the bucket. Object keys are random and carry no PHI.
"""

import base64
import hashlib
import logging
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from cryptography.fernet import Fernet

from app.config import get_settings

log = logging.getLogger(__name__)


class Storage(Protocol):
    def put(self, data: bytes) -> str: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


def _fernet() -> Fernet:
    s = get_settings()
    if s.file_encryption_key:
        return Fernet(s.file_encryption_key.get_secret_value().encode())
    if not (s.is_dev or s.is_test):
        raise RuntimeError("FILE_ENCRYPTION_KEY is required outside development")
    # Development only: derive a stable key from SECRET_KEY so files survive restarts.
    digest = hashlib.sha256(b"augastam-dev-files:" + s.secret_key.get_secret_value().encode())
    return Fernet(base64.urlsafe_b64encode(digest.digest()))


def _new_key() -> str:
    return secrets.token_hex(16)


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.f = _fernet()

    def _path(self, key: str) -> Path:
        if not key.isalnum():
            raise ValueError("bad storage key")
        return self.root / f"{key}.bin"

    def put(self, data: bytes) -> str:
        key = _new_key()
        self._path(key).write_bytes(self.f.encrypt(data))
        return key

    def get(self, key: str) -> bytes:
        return self.f.decrypt(self._path(key).read_bytes())

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3Storage:
    def __init__(self) -> None:
        import boto3

        s = get_settings()
        self.bucket = s.s3_bucket or ""
        self.client: Any = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint_url,
            region_name=s.s3_region,
            aws_access_key_id=s.s3_access_key_id.get_secret_value() if s.s3_access_key_id else None,
            aws_secret_access_key=(
                s.s3_secret_access_key.get_secret_value() if s.s3_secret_access_key else None
            ),
        )
        self.f = _fernet()

    def put(self, data: bytes) -> str:
        key = _new_key()
        self.client.put_object(Bucket=self.bucket, Key=f"files/{key}", Body=self.f.encrypt(data))
        return key

    def get(self, key: str) -> bytes:
        obj = self.client.get_object(Bucket=self.bucket, Key=f"files/{key}")
        return self.f.decrypt(obj["Body"].read())

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=f"files/{key}")


@lru_cache(maxsize=1)
def get_storage() -> Storage:
    s = get_settings()
    if s.storage_backend == "s3":
        return S3Storage()
    return LocalStorage(s.upload_dir)
