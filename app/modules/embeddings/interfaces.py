from abc import ABC, abstractmethod


class EmbeddingProvider(ABC):
    name: str
    model: str
    model_version: str
    dimension: int

    @abstractmethod
    async def embed_text(self, text: str) -> list[float]:
        raise NotImplementedError

    @abstractmethod
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class ImageEmbeddingProvider(ABC):
    name: str
    model: str
    model_version: str
    dimension: int

    @abstractmethod
    async def embed_image(self, image_bytes: bytes) -> list[float]:
        raise NotImplementedError
