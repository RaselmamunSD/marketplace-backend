import asyncio

import httpx

from app.modules.embeddings.interfaces import EmbeddingProvider


class OpenAIEmbeddingProvider(EmbeddingProvider):
    name = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "text-embedding-3-small",
        model_version: str = "v1",
        dimension: int = 1536,
        timeout_seconds: float = 10.0,
        max_retries: int = 3,
        max_input_chars: int = 4000,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.model_version = model_version
        self.dimension = dimension
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.max_input_chars = max_input_chars

    async def embed_text(self, text: str) -> list[float]:
        vecs = await self.embed_texts([text])
        return vecs[0]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        clipped = [t[: self.max_input_chars] for t in texts]
        body: dict = {"model": self.model, "input": clipped}
        # Use provider's documented dimensions parameter only when supported
        if self.model.startswith("text-embedding-3"):
            body["dimensions"] = self.dimension

        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    resp = await client.post(
                        "https://api.openai.com/v1/embeddings",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                        json=body,
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    data = sorted(payload["data"], key=lambda x: x["index"])
                    vectors = [item["embedding"] for item in data]
                    for v in vectors:
                        if len(v) != self.dimension:
                            raise ValueError(
                                f"Expected {self.dimension} dims, provider returned {len(v)}."
                            )
                    return vectors
            except Exception as exc:
                last_err = exc
                if attempt + 1 < self.max_retries:
                    await asyncio.sleep(0.5 * (2**attempt))
        assert last_err is not None
        raise last_err
