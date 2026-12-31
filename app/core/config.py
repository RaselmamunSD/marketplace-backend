from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "AponBazar"
    app_env: str = "development"  # development | test | staging | production
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    # Security — override SECRET_KEY in staging/production via env var
    secret_key: str = Field(default="dev-insecure-change-me-use-64-char-csprng-in-production")
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30
    cookie_secure: bool = False
    cookie_domain: str | None = None
    cors_origins: str = "http://localhost:3000,http://localhost:3001"

    # Rate limiting / auth lockout
    login_max_attempts: int = 5
    otp_expire_seconds: int = 300
    otp_max_attempts: int = 5
    otp_resend_cooldown_seconds: int = 60

    # Database
    database_url: str = "sqlite+aiosqlite:///./aponbazar_dev.db"
    db_echo: bool = False

    # Redis & Search (optional in local dev/test; fallback adapters used when unreachable)
    redis_url: str | None = None
    cache_key_prefix: str = "aponbazar:"
    cache_default_ttl_seconds: int = 120
    # Celery + RabbitMQ background workers (optional in local dev/test)
    celery_enabled: bool = False
    celery_broker_url: str | None = None  # e.g. amqp://user:pass@rabbitmq:5672//
    celery_result_backend: str | None = None  # e.g. redis://redis:6379/2
    celery_task_always_eager: bool = False
    search_engine: str = "local"  # local | meilisearch
    meilisearch_url: str | None = None
    meilisearch_api_key: str | None = None
    meilisearch_index: str = "listings"

    # Media storage
    media_storage_backend: str = "local"  # local | s3
    media_local_dir: str = str(Path("var") / "media")
    media_public_base_url: str = "/media"
    media_max_bytes: int = 10 * 1024 * 1024  # 10 MB

    # Marketplace policy defaults
    default_currency: str = "BDT"
    default_free_ad_limit: int = 5
    default_ad_expiry_days: int = 30
    require_ad_pre_moderation: bool = False  # set True for strict pre-moderation launch

    # Feature flags (regulated features disabled by default)
    feature_secure_orders: bool = False
    feature_escrow_enabled: bool = False
    feature_overseas_jobs: bool = False
    maintenance_mode: bool = False

    # Providers
    sms_provider: str = "sandbox"  # sandbox | external
    firebase_project_id: str | None = None
    fcm_enabled: bool = True
    fcm_credentials_json_path: str | None = None
    fcm_credentials_json: str | None = None
    log_level: str = "INFO"

    # AI Service (provider abstraction, cost caps, safe fallbacks)
    ai_enabled: bool = True
    ai_primary_provider: str = "fallback"  # gemini | openai | fallback
    ai_fallback_provider: str = "fallback"  # openai | gemini | fallback
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    ai_timeout_seconds: float = 8.0
    ai_daily_budget_usd: float = 5.0
    ai_user_rate_limit_per_min: int = 20

    # pgvector Embeddings & Hybrid Search
    embedding_provider: str = "local"  # openai | local
    embedding_model: str = "text-embedding-3-small"
    embedding_model_version: str = "v1"
    embedding_dimension: int = 1536
    embedding_image_dimension: int = 512
    embedding_batch_size: int = 100
    embedding_max_retries: int = 3
    embedding_timeout_seconds: float = 10.0
    embedding_max_input_chars: int = 4000
    vector_distance_metric: str = "cosine"  # cosine | l2 | inner_product
    rrf_k: int = 60
    semantic_search_enabled: bool = True
    image_search_enabled: bool = True
    hybrid_search_enabled: bool = True
    personalized_recommendations_enabled: bool = True
    embeddings_paused: bool = False

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.is_production and settings.secret_key.startswith("dev-insecure-"):
        raise RuntimeError("SECRET_KEY must be set to a strong secret in production.")
    return settings
