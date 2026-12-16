"""Uploaded-file storage (PRD V1.1 section 6.1: MinIO, local first).

The service boundary is this module: ``put`` / ``get`` /
``delete`` by opaque key. ``LocalFileStore`` is the verified
default (PRD explicitly allows local storage for the first
edition). ``MinioFileStore`` implements the same boundary
against a real MinIO/S3 endpoint and is selected purely by
configuration (``RAG_STORAGE_BACKEND=minio`` + endpoint /
bucket / credentials) -- but it has NOT been verified against
a live MinIO server on this machine (no Docker here); the unit
tests exercise it only through an injected fake client. Docs
must keep that distinction.
"""

from __future__ import annotations

import re
from pathlib import Path


class StorageError(RuntimeError):
    pass


_SAFE_KEY = re.compile(r"^[A-Za-z0-9._/-]+$")


def _check_key(key: str) -> str:
    if not _SAFE_KEY.match(key) or ".." in key.split("/"):
        raise StorageError(f"unsafe storage key: {key!r}")
    return key


class LocalFileStore:
    """Files under a configured directory (verified locally)."""

    backend = "local"

    def __init__(self, root: str) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, key: str, content: bytes) -> str:
        path = self.root / _check_key(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return key

    def get(self, key: str) -> bytes:
        path = self.root / _check_key(key)
        if not path.is_file():
            raise StorageError(f"stored file not found: {key}")
        return path.read_bytes()

    def delete(self, key: str) -> None:
        path = self.root / _check_key(key)
        path.unlink(missing_ok=True)


class MinioFileStore:
    """MinIO / S3-compatible storage (config-selected, unverified
    against a live server -- see module docstring)."""

    backend = "minio"

    def __init__(
        self,
        endpoint: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        *,
        secure: bool = False,
        client=None,
    ) -> None:
        self.bucket = bucket
        if client is not None:
            self._client = client
        else:
            try:
                from minio import Minio
            except ImportError as exc:
                raise StorageError(
                    "minio package is not installed; install it or "
                    "use RAG_STORAGE_BACKEND=local"
                ) from exc
            if not endpoint or not bucket:
                raise StorageError(
                    "RAG_MINIO_ENDPOINT and RAG_MINIO_BUCKET are "
                    "required when RAG_STORAGE_BACKEND=minio"
                )
            self._client = Minio(
                endpoint,
                access_key=access_key or None,
                secret_key=secret_key or None,
                secure=secure,
            )
        if not self._client.bucket_exists(bucket):
            self._client.make_bucket(bucket)

    def put(self, key: str, content: bytes) -> str:
        import io

        self._client.put_object(
            self.bucket, _check_key(key), io.BytesIO(content), len(content)
        )
        return key

    def get(self, key: str) -> bytes:
        response = self._client.get_object(self.bucket, _check_key(key))
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def delete(self, key: str) -> None:
        self._client.remove_object(self.bucket, _check_key(key))


def get_file_store(settings):
    backend = str(settings.rag_storage_backend or "local").strip().lower()
    if backend == "local":
        return LocalFileStore(settings.rag_storage_dir)
    if backend == "minio":
        return MinioFileStore(
            settings.rag_minio_endpoint,
            settings.rag_minio_bucket,
            settings.rag_minio_access_key,
            settings.rag_minio_secret_key,
            secure=settings.rag_minio_secure,
        )
    raise StorageError(
        f"unknown RAG_STORAGE_BACKEND {backend!r}; expected local or minio"
    )
