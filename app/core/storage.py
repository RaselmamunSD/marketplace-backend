from abc import ABC, abstractmethod
from pathlib import Path

from app.core.config import get_settings


class StorageBackend(ABC):
    @abstractmethod
    def save_bytes(self, key: str, content: bytes, content_type: str) -> str:
        """Persist bytes under `key` and return public URL (or private key)."""

    @abstractmethod
    def read_bytes(self, key: str) -> bytes:
        """Read bytes for `key`."""

    @abstractmethod
    def delete(self, key: str) -> None:
        """Delete object if present."""

    @abstractmethod
    def public_url(self, key: str) -> str:
        """Return public URL for `key`."""


class LocalStorageBackend(StorageBackend):
    def __init__(self, base_dir: str, public_base_url: str) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.public_base_url = public_base_url.rstrip("/")

    def _resolve(self, key: str) -> Path:
        clean = key.lstrip("/").replace("\\", "/")
        if ".." in clean.split("/"):
            raise ValueError("Invalid storage key (path traversal blocked).")
        target = (self.base_dir / clean).resolve()
        if not str(target).startswith(str(self.base_dir)):
            raise ValueError("Resolved path escapes storage root.")
        return target

    def save_bytes(self, key: str, content: bytes, content_type: str) -> str:
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return self.public_url(key)

    def read_bytes(self, key: str) -> bytes:
        return self._resolve(key).read_bytes()

    def delete(self, key: str) -> None:
        target = self._resolve(key)
        if target.exists():
            target.unlink()

    def public_url(self, key: str) -> str:
        return f"{self.public_base_url}/{key.lstrip('/')}"


_storage_instance: StorageBackend | None = None


def get_storage() -> StorageBackend:
    global _storage_instance
    if _storage_instance is None:
        settings = get_settings()
        _storage_instance = LocalStorageBackend(
            base_dir=settings.media_local_dir,
            public_base_url=settings.media_public_base_url,
        )
    return _storage_instance


def reset_storage(backend: StorageBackend | None = None) -> None:
    global _storage_instance
    _storage_instance = backend
