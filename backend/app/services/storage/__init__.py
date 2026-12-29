"""Storage service abstractions and lazy provider factory."""

from __future__ import annotations

import os
import shutil
from abc import ABC, abstractmethod
from pathlib import Path
from typing import BinaryIO, Optional

from app.core.config import settings


class StorageService(ABC):
    """Abstract storage service for media files."""

    @abstractmethod
    def save(self, key: str, content: BinaryIO) -> str:
        """Save content to storage and return the storage key."""
        raise NotImplementedError

    @abstractmethod
    def open(self, key: str) -> Optional[BinaryIO]:
        """Open a file for reading."""
        raise NotImplementedError

    @abstractmethod
    def delete(self, key: str) -> bool:
        """Delete a file from storage."""
        raise NotImplementedError

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Check if a file exists in storage."""
        raise NotImplementedError

    def get_path(self, key: str) -> str:
        """Get the absolute filesystem path for a key."""
        raise NotImplementedError

    @abstractmethod
    def get_url(self, key: str) -> str:
        """Get a URL for accessing the file."""
        raise NotImplementedError


class LocalStorageService(StorageService):
    """Local filesystem storage implementation."""

    def __init__(self, root: str = None):
        self.root = Path(root or settings.MEDIA_STORAGE_ROOT).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _get_full_path(self, key: str) -> Path:
        """Resolve the full path for a storage key, preventing path traversal."""
        full_path = (self.root / key).resolve()
        try:
            full_path.relative_to(self.root)
        except ValueError:
            raise ValueError(f"Invalid storage key: {key}")
        return full_path

    def open(self, key: str) -> Optional[BinaryIO]:
        """Open a file for reading."""
        full_path = self._get_full_path(key)
        if not full_path.exists():
            return None
        return open(full_path, "rb")

    def exists(self, key: str) -> bool:
        """Check if a file exists."""
        return self._get_full_path(key).exists()

    def save(self, key: str, content: BinaryIO) -> str:
        full_path = self._get_full_path(key)
        full_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = full_path.with_name(f".{full_path.name}.uploading")
        try:
            with open(temporary_path, "wb") as output:
                shutil.copyfileobj(content, output, length=1024 * 1024)
                output.flush()
            temporary_path.replace(full_path)
        finally:
            if temporary_path.exists():
                temporary_path.unlink(missing_ok=True)
        return key

    def delete(self, key: str) -> bool:
        full_path = self._get_full_path(key)
        if not full_path.exists():
            return False
        if not full_path.is_file():
            raise ValueError(f"Storage key is not a file: {key}")
        full_path.unlink()
        return True

    def get_url(self, key: str) -> str:
        return self._get_full_path(key).as_uri()

    def get_path(self, key: str) -> str:
        """Get the absolute filesystem path."""
        return str(self._get_full_path(key))


class StorageManager:
    """Lazy wrapper around optional cloud storage backends (S3)."""

    def __init__(self):
        self._s3 = None

    @property
    def s3(self):
        if self._s3 is None:
            from app.services.storage.s3_storage import S3StorageService
            self._s3 = S3StorageService()
        return self._s3


_local_storage = LocalStorageService()
_storage_manager: Optional[StorageManager] = None


def get_storage_manager() -> StorageManager:
    """Return lazily initialized cloud storage manager."""
    global _storage_manager
    if _storage_manager is None:
        _storage_manager = StorageManager()
    return _storage_manager


def get_storage_service() -> StorageService:
    # Either source saying s3 fails fast: config refuses s3 at boot, and
    # a post-boot env/settings override must not resurrect it either.
    providers = {settings.STORAGE_PROVIDER.lower(),
                 os.environ.get("STORAGE_PROVIDER", "").lower()}
    if "s3" in providers:
        # Fail fast, honestly (H-3): config already refuses s3 at boot;
        # an env override after boot must not resurrect per-request 500s
        # from the 39 get_path call sites S3 cannot serve.
        raise RuntimeError(
            "STORAGE_PROVIDER=s3 is not supported yet: media streaming, "
            "proxies, rendering and backup require local filesystem paths. "
            "Use STORAGE_PROVIDER=local."
        )
    return _local_storage
