from dataclasses import dataclass

from app.core.config import get_settings


@dataclass(frozen=True)
class EmbeddingConfig:
    provider: str
    model: str
    model_version: str
    dimension: int
    image_dimension: int
    batch_size: int
    max_retries: int
    timeout_seconds: float
    max_input_chars: int
    distance_metric: str
    rrf_k: int
    semantic_enabled: bool
    image_enabled: bool
    hybrid_enabled: bool
    personalized_enabled: bool


# Initial configurable weights for user interest vectors & duplicate risk scoring
INTEREST_WEIGHTS: dict[str, float] = {
    "favorite": 5.0,
    "offer": 4.0,
    "repeat_view": 3.0,
    "view": 1.0,
}

DUPLICATE_THRESHOLDS: dict[str, float] = {
    "low": 0.40,
    "medium": 0.65,
    "high": 0.85,
}


def get_embedding_config() -> EmbeddingConfig:
    s = get_settings()
    return EmbeddingConfig(
        provider=s.embedding_provider,
        model=s.embedding_model,
        model_version=s.embedding_model_version,
        dimension=s.embedding_dimension,
        image_dimension=s.embedding_image_dimension,
        batch_size=s.embedding_batch_size,
        max_retries=s.embedding_max_retries,
        timeout_seconds=s.embedding_timeout_seconds,
        max_input_chars=s.embedding_max_input_chars,
        distance_metric=s.vector_distance_metric,
        rrf_k=s.rrf_k,
        semantic_enabled=s.semantic_search_enabled,
        image_enabled=s.image_search_enabled,
        hybrid_enabled=s.hybrid_search_enabled,
        personalized_enabled=s.personalized_recommendations_enabled,
    )
