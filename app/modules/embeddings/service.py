import hashlib
import io
import logging
import math
import re
import time
from collections import deque
from typing import Any

from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import get_cache, make_cache_key
from app.core.config import get_settings
from app.core.exceptions import NotFoundError, ValidationAppError
from app.core.storage import get_storage
from app.modules.admin.service import record_audit
from app.modules.ai.models import FraudSignal
from app.modules.auth.models import User
from app.modules.categories.models import Category
from app.modules.chat.models import Offer
from app.modules.embeddings.config import (
    DUPLICATE_THRESHOLDS,
    INTEREST_WEIGHTS,
    get_embedding_config,
)
from app.modules.embeddings.interfaces import EmbeddingProvider, ImageEmbeddingProvider
from app.modules.embeddings.models import (
    DEFAULT_IMAGE_EMBEDDING_DIM,
    DEFAULT_TEXT_EMBEDDING_DIM,
    EmbeddingJob,
    ListingImageEmbedding,
    ListingTextEmbedding,
)
from app.modules.embeddings.providers.local_provider import (
    LocalImageEmbeddingProvider,
    LocalMultilingualEmbeddingProvider,
)
from app.modules.embeddings.providers.openai_provider import OpenAIEmbeddingProvider
from app.modules.embeddings.repository import (
    cosine_similarity,
    delete_embeddings_for_listing,
    get_text_embedding,
    record_embedding_job,
    search_image_vectors,
    search_text_vectors,
    upsert_image_embedding,
    upsert_text_embedding,
    upsert_user_interest_embedding,
    validate_vector_dim,
)
from app.modules.listings.models import Favorite, Listing, ListingLocation
from app.modules.listings.service import serialize_listing
from app.modules.media.models import MediaAsset
from app.modules.search.service import execute_search

logger = logging.getLogger("aponbazar.embeddings")

# Regex scrubbers to ensure private PII never enters vector source text
_PHONE_RE = re.compile(r"(?:\+?88)?01[3-9]\d{8}")
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_LONG_DIGIT_RE = re.compile(r"\b\d{10,17}\b")  # NID / bank / card numbers

ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
PUBLIC_SEARCH_STATUSES = ("active", "reserved")

# Mutable runtime pause flag (toggled by admin endpoint)
_runtime_paused: bool | None = None

# In-process observability counters (mirrored alongside DB counts for admin dashboard)
_metrics_state: dict[str, Any] = {
    "embedding_requests": 0,
    "embedding_failures": 0,
    "estimated_tokens": 0,
    "estimated_cost_usd": 0.0,
    "search_requests": 0,
    "cache_hits": 0,
    "cache_misses": 0,
    "latencies_ms": deque(maxlen=500),
}

_text_provider_override: EmbeddingProvider | None = None
_image_provider_override: ImageEmbeddingProvider | None = None


def set_provider_overrides(
    *,
    text_provider: EmbeddingProvider | None = None,
    image_provider: ImageEmbeddingProvider | None = None,
) -> None:
    """Allow tests or DI to swap embedding providers cleanly."""
    global _text_provider_override, _image_provider_override
    _text_provider_override = text_provider
    _image_provider_override = image_provider


def is_embeddings_paused() -> bool:
    if _runtime_paused is not None:
        return _runtime_paused
    return get_settings().embeddings_paused


def set_embeddings_paused(paused: bool) -> bool:
    global _runtime_paused
    _runtime_paused = paused
    return _runtime_paused


def get_text_provider() -> EmbeddingProvider:
    if _text_provider_override is not None:
        return _text_provider_override
    settings = get_settings()
    cfg = get_embedding_config()
    if cfg.provider == "openai" and settings.openai_api_key:
        return OpenAIEmbeddingProvider(
            api_key=settings.openai_api_key,
            model=cfg.model,
            model_version=cfg.model_version,
            dimension=cfg.dimension,
            timeout_seconds=cfg.timeout_seconds,
            max_retries=cfg.max_retries,
            max_input_chars=cfg.max_input_chars,
        )
    return LocalMultilingualEmbeddingProvider(
        model="local-bn-en-hash-v1",
        model_version=cfg.model_version,
        dimension=DEFAULT_TEXT_EMBEDDING_DIM,
    )


def get_image_provider() -> ImageEmbeddingProvider:
    if _image_provider_override is not None:
        return _image_provider_override
    cfg = get_embedding_config()
    return LocalImageEmbeddingProvider(
        model="local-rgb-grid-v1",
        model_version=cfg.model_version,
        dimension=DEFAULT_IMAGE_EMBEDDING_DIM,
    )


def _cache_key(prefix: str, payload: dict[str, Any]) -> str:
    return make_cache_key(f"emb:{prefix}", payload)


async def _cache_get(key: str) -> Any | None:
    value = await get_cache().get(key)
    if value is None:
        _metrics_state["cache_misses"] += 1
        return None
    _metrics_state["cache_hits"] += 1
    return value


async def _cache_set(key: str, value: Any, ttl_seconds: int = 120) -> None:
    await get_cache().set(key, value, ttl_seconds=ttl_seconds)


def invalidate_embedding_caches(prefix: str | None = None) -> int:
    cfg = get_settings()
    full_prefix = f"{cfg.cache_key_prefix}emb:{prefix}:" if prefix else f"{cfg.cache_key_prefix}emb:"
    return get_cache().clear_sync(full_prefix)


async def invalidate_embedding_caches_async(prefix: str | None = None) -> int:
    cfg = get_settings()
    full_prefix = f"{cfg.cache_key_prefix}emb:{prefix}:" if prefix else f"{cfg.cache_key_prefix}emb:"
    return await get_cache().invalidate_prefix(full_prefix)


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _estimate_cost_usd(provider_name: str, model: str, tokens: int) -> float:
    if provider_name != "openai":
        return 0.0
    rate_per_1m = 0.13 if "large" in model else 0.02
    return (tokens / 1_000_000.0) * rate_per_1m


def _scrub_pii(text: str) -> str:
    cleaned = _PHONE_RE.sub(" ", text)
    cleaned = _EMAIL_RE.sub(" ", cleaned)
    cleaned = _LONG_DIGIT_RE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def build_listing_source_text(listing: Listing, category: Category | None = None) -> str:
    """Build allowlisted, PII-free text for semantic embedding.

    Strictly excludes phone numbers, emails, NID/account numbers, exact GPS coordinates,
    passwords, tokens, private chat messages, and internal moderation notes.
    """
    parts: list[str] = []
    if listing.title:
        parts.append(f"Title: {_scrub_pii(listing.title)}")
    if category is not None:
        parts.append(f"Category: {category.name_en} {category.name_bn}".strip())
    if listing.brand:
        parts.append(f"Brand: {_scrub_pii(listing.brand)}")
    if listing.model:
        parts.append(f"Model: {_scrub_pii(listing.model)}")
    if listing.condition:
        parts.append(f"Condition: {listing.condition}")
    for attr in sorted(listing.attributes, key=lambda a: a.attribute_code):
        val = _scrub_pii(str(attr.value_json))
        if val:
            parts.append(f"{attr.attribute_code}: {val}")
    if listing.location and listing.location.public_area_label:
        parts.append(f"Location: {_scrub_pii(listing.location.public_area_label)}")
    if listing.description:
        parts.append(f"Description: {_scrub_pii(listing.description)}")
    cfg = get_embedding_config()
    return "\n".join(parts)[: cfg.max_input_chars]


def compute_content_hash(content: str | bytes) -> str:
    data = content.encode("utf-8") if isinstance(content, str) else content
    return hashlib.sha256(data).hexdigest()


def reciprocal_rank_fusion(
    rankings: list[list[str]],
    *,
    k: int = 60,
    weights: list[float] | None = None,
) -> list[tuple[str, float]]:
    """Combine ranked ID lists with RRF: score = Σ w_i / (k + rank_i)."""
    scores: dict[str, float] = {}
    for idx, ranking in enumerate(rankings):
        w = weights[idx] if weights and idx < len(weights) else 1.0
        seen: set[str] = set()
        for rank, item_id in enumerate(ranking, start=1):
            if item_id in seen:
                continue
            seen.add(item_id)
            scores[item_id] = scores.get(item_id, 0.0) + (w / (k + rank))
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


def compute_weighted_centroid(
    weighted_vectors: list[tuple[list[float], float]],
    dimension: int = DEFAULT_TEXT_EMBEDDING_DIM,
) -> list[float] | None:
    if not weighted_vectors:
        return None
    acc = [0.0] * dimension
    total_w = 0.0
    for vec, weight in weighted_vectors:
        if weight <= 0 or len(vec) != dimension:
            continue
        for i in range(dimension):
            acc[i] += vec[i] * weight
        total_w += weight
    if total_w <= 0.0:
        return None
    acc = [v / total_w for v in acc]
    norm = math.sqrt(sum(v * v for v in acc))
    if norm == 0.0:
        return None
    return [v / norm for v in acc]


def _hamming_distance_hex(h1: str, h2: str) -> int:
    try:
        return (int(h1, 16) ^ int(h2, 16)).bit_count()
    except (ValueError, TypeError):
        return 64


def compute_duplicate_risk_score(
    *,
    text_sim: float,
    image_sim: float,
    min_dhash_dist: int,
    same_seller: bool,
    price_ratio: float,
    title_overlap: float,
) -> tuple[float, str, list[str]]:
    """Multi-signal duplicate scoring (never relies on vector similarity alone)."""
    score = 0.0
    reasons: list[str] = []

    if text_sim >= 0.85:
        score += 0.35
        reasons.append(f"High text similarity ({text_sim:.2f})")
    elif text_sim >= 0.68:
        score += 0.18
        reasons.append(f"Moderate text similarity ({text_sim:.2f})")

    if image_sim >= 0.94 or min_dhash_dist <= 4:
        score += 0.35
        reasons.append("Near-identical image match")
    elif image_sim >= 0.82 or min_dhash_dist <= 10:
        score += 0.18
        reasons.append("Similar product image")

    if same_seller:
        score += 0.15
        reasons.append("Same seller account")

    if title_overlap >= 0.80:
        score += 0.10
        reasons.append("Very similar title wording")

    if 0.0 < price_ratio <= 0.05:
        score += 0.05
        reasons.append("Matching price point")

    score = round(min(1.0, score), 3)
    if score >= DUPLICATE_THRESHOLDS["high"]:
        level = "high"
    elif score >= DUPLICATE_THRESHOLDS["medium"]:
        level = "medium"
    else:
        level = "low"
    return score, level, reasons


async def embed_listing_text(
    db: AsyncSession, listing_id: str, *, force: bool = False
) -> dict[str, Any]:
    if is_embeddings_paused():
        return {"listing_id": listing_id, "status": "paused"}

    listing = await db.scalar(
        select(Listing).where(Listing.id == listing_id).execution_options(populate_existing=True)
    )
    if listing is None or listing.deleted_at is not None or listing.status not in PUBLIC_SEARCH_STATUSES:
        await delete_embeddings_for_listing(db, listing_id)
        await db.commit()
        await invalidate_embedding_caches_async()
        return {"listing_id": listing_id, "status": "deleted"}

    category = await db.get(Category, listing.category_id)
    source_text = build_listing_source_text(listing, category)
    source_hash = compute_content_hash(source_text)
    provider = get_text_provider()

    existing = await get_text_embedding(db, listing_id)
    if (
        not force
        and existing is not None
        and existing.embedding_status == "ready"
        and existing.source_text_hash == source_hash
        and existing.embedding_model == provider.model
        and existing.model_version == provider.model_version
    ):
        return {"listing_id": listing_id, "status": "skipped_unchanged", "model": provider.model}

    t0 = time.monotonic()
    _metrics_state["embedding_requests"] += 1
    try:
        vec = await provider.embed_text(source_text)
        validate_vector_dim(vec, DEFAULT_TEXT_EMBEDDING_DIM)
        tokens = _estimate_tokens(source_text)
        _metrics_state["estimated_tokens"] += tokens
        _metrics_state["estimated_cost_usd"] += _estimate_cost_usd(
            provider.name, provider.model, tokens
        )
        await upsert_text_embedding(
            db,
            listing_id=listing_id,
            embedding=vec,
            provider=provider.name,
            model=provider.model,
            model_version=provider.model_version,
            source_text_hash=source_hash,
            status="ready",
        )
        await record_embedding_job(
            db, entity_type="listing_text", entity_id=listing_id, job_status="done"
        )
        await db.commit()
        await invalidate_embedding_caches_async()
        _metrics_state["latencies_ms"].append(int((time.monotonic() - t0) * 1000))
        return {"listing_id": listing_id, "status": "ready", "model": provider.model}
    except Exception as exc:
        _metrics_state["embedding_failures"] += 1
        logger.warning("Text embedding failed for listing=%s: %s", listing_id, exc)
        await record_embedding_job(
            db,
            entity_type="listing_text",
            entity_id=listing_id,
            job_status="failed",
            error_message=str(exc),
        )
        await db.commit()
        return {"listing_id": listing_id, "status": "failed", "error": str(exc)[:300]}


async def embed_listing_images(
    db: AsyncSession, listing_id: str, *, force: bool = False
) -> dict[str, Any]:
    if is_embeddings_paused():
        return {"listing_id": listing_id, "status": "paused", "images_indexed": 0}

    listing = await db.scalar(
        select(Listing).where(Listing.id == listing_id).execution_options(populate_existing=True)
    )
    if listing is None or listing.deleted_at is not None or listing.status not in PUBLIC_SEARCH_STATUSES:
        return {"listing_id": listing_id, "status": "skipped", "images_indexed": 0}

    provider = get_image_provider()
    storage = get_storage()
    indexed = 0

    for img in listing.images:
        asset = await db.get(MediaAsset, img.media_id)
        if asset is None or asset.deleted_at is not None:
            continue
        try:
            raw_bytes = storage.read_bytes(asset.storage_key)
        except Exception:
            continue
        img_hash = compute_content_hash(raw_bytes)
        if not force:
            existing = await db.scalar(
                select(ListingImageEmbedding).where(ListingImageEmbedding.image_id == img.id)
            )
            if (
                existing is not None
                and existing.source_image_hash == img_hash
                and existing.embedding_model == provider.model
                and existing.model_version == provider.model_version
            ):
                indexed += 1
                continue
        try:
            vec = await provider.embed_image(raw_bytes)
            validate_vector_dim(vec, DEFAULT_IMAGE_EMBEDDING_DIM)
            await upsert_image_embedding(
                db,
                listing_id=listing_id,
                image_id=img.id,
                embedding=vec,
                provider=provider.name,
                model=provider.model,
                model_version=provider.model_version,
                source_image_hash=img_hash,
                status="ready",
            )
            indexed += 1
        except Exception as exc:
            _metrics_state["embedding_failures"] += 1
            await record_embedding_job(
                db,
                entity_type="listing_image",
                entity_id=img.id,
                job_status="failed",
                error_message=str(exc),
            )

    await db.commit()
    return {"listing_id": listing_id, "status": "ready", "images_indexed": indexed}


async def sync_listing_embeddings_safe(db: AsyncSession, listing_id: str) -> None:
    """Lifecycle hook called on publish/approve/update/delete; never breaks listing writes.

    When RabbitMQ/Celery is enabled (`CELERY_ENABLED=true` + `CELERY_BROKER_URL`), publishes
    idempotent background jobs to the `embeddings` queue; otherwise falls back inline.
    """
    try:
        listing = await db.scalar(
            select(Listing).where(Listing.id == listing_id).execution_options(populate_existing=True)
        )
        if listing is None or listing.deleted_at is not None or listing.status not in PUBLIC_SEARCH_STATUSES:
            await delete_embeddings_for_listing(db, listing_id)
            await db.commit()
            await invalidate_embedding_caches_async()
            return

        from app.core.celery_app import enqueue_task, is_broker_configured

        if is_broker_configured():
            from app.modules.embeddings.tasks import (
                embed_listing_images_task,
                embed_listing_text_task,
            )

            queued_text = enqueue_task(embed_listing_text_task, listing_id)
            if queued_text:
                if listing.images:
                    enqueue_task(embed_listing_images_task, listing_id)
                return

        await embed_listing_text(db, listing_id)
        if listing.images:
            await embed_listing_images(db, listing_id)
        await detect_duplicate_risk(db, listing_id, persist_signal=True)
    except Exception as exc:
        logger.warning("Embedding sync hook degraded gracefully listing=%s: %s", listing_id, exc)


async def _hydrate_listings(
    db: AsyncSession, ranked: list[tuple[str, float]], *, score_key: str = "similarity_score"
) -> list[dict[str, Any]]:
    if not ranked:
        return []
    ids = [lid for lid, _ in ranked]
    rows = (
        await db.scalars(
            select(Listing).where(
                Listing.id.in_(ids),
                Listing.deleted_at.is_(None),
                Listing.status.in_(PUBLIC_SEARCH_STATUSES),
            )
        )
    ).all()
    by_id = {r.id: r for r in rows}
    items: list[dict[str, Any]] = []
    for lid, score in ranked:
        listing = by_id.get(lid)
        if listing is None:
            continue
        doc = serialize_listing(listing, include_private=False)
        doc[score_key] = round(float(score), 4)
        items.append(doc)
    return items


async def semantic_search(
    db: AsyncSession,
    *,
    query: str,
    category_id: str | None = None,
    division_id: str | None = None,
    district_id: str | None = None,
    area_id: str | None = None,
    condition: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    limit: int = 20,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cfg = get_embedding_config()
    if not cfg.semantic_enabled:
        return [], {"mode": "semantic_disabled", "cached": False}

    provider = get_text_provider()
    ck = _cache_key(
        "semantic",
        {
            "q": query.strip().lower(),
            "cat": category_id,
            "div": division_id,
            "dist": district_id,
            "area": area_id,
            "cond": condition,
            "min": min_price,
            "max": max_price,
            "lim": limit,
            "model": provider.model,
            "ver": provider.model_version,
        },
    )
    cached = await _cache_get(ck)
    if cached is not None:
        return cached, {"mode": "semantic", "cached": True, "model": provider.model}

    t0 = time.monotonic()
    _metrics_state["search_requests"] += 1
    query_vec = await provider.embed_text(query.strip()[: cfg.max_input_chars])
    ranked = await search_text_vectors(
        db,
        query_vec=query_vec,
        model=provider.model,
        model_version=provider.model_version,
        metric=cfg.distance_metric,
        limit=limit,
        allowed_statuses=PUBLIC_SEARCH_STATUSES,
        category_id=category_id,
        division_id=division_id,
        district_id=district_id,
        area_id=area_id,
        condition=condition,
        min_price=min_price,
        max_price=max_price,
    )
    items = await _hydrate_listings(db, ranked, score_key="similarity_score")
    await _cache_set(ck, items, ttl_seconds=90)
    latency_ms = int((time.monotonic() - t0) * 1000)
    _metrics_state["latencies_ms"].append(latency_ms)
    return items, {"mode": "semantic", "cached": False, "model": provider.model, "latency_ms": latency_ms}


async def hybrid_search(
    db: AsyncSession,
    *,
    params: dict[str, Any],
    mode: str = "hybrid",
) -> tuple[list[dict[str, Any]], int, dict[str, Any]]:
    """Orchestrate Meilisearch/keyword search + pgvector semantic search using RRF.

    Gracefully degrades when either engine fails or returns no matches.
    """
    cfg = get_embedding_config()
    query = (params.get("q") or "").strip()
    page = int(params.get("page") or 1)
    limit = int(params.get("limit") or 20)
    candidate_limit = min(60, max(limit * 2, 30))

    if mode == "keyword" or not query or (mode == "hybrid" and not cfg.hybrid_enabled):
        items, total = await execute_search(db, params)
        return items, total, {"mode": "keyword", "degraded": False}

    if mode == "semantic":
        items, meta = await semantic_search(
            db,
            query=query,
            category_id=params.get("category_id"),
            division_id=params.get("division_id"),
            district_id=params.get("district_id"),
            area_id=params.get("area_id"),
            condition=params.get("condition"),
            min_price=params.get("min_price"),
            max_price=params.get("max_price"),
            limit=limit,
        )
        return items, len(items), meta

    # Hybrid RRF mode
    kw_items: list[dict[str, Any]] = []
    sem_items: list[dict[str, Any]] = []
    kw_ok = True
    sem_ok = True

    try:
        kw_params = {**params, "page": 1, "limit": candidate_limit}
        kw_items, _ = await execute_search(db, kw_params)
    except Exception as exc:
        kw_ok = False
        logger.warning("Keyword search unavailable during hybrid search: %s", exc)

    try:
        sem_items, _ = await semantic_search(
            db,
            query=query,
            category_id=params.get("category_id"),
            division_id=params.get("division_id"),
            district_id=params.get("district_id"),
            area_id=params.get("area_id"),
            condition=params.get("condition"),
            min_price=params.get("min_price"),
            max_price=params.get("max_price"),
            limit=candidate_limit,
        )
    except Exception as exc:
        sem_ok = False
        logger.warning("Semantic search unavailable during hybrid search: %s", exc)

    if kw_ok and not sem_ok:
        return kw_items[(page - 1) * limit : page * limit], len(kw_items), {
            "mode": "keyword_fallback",
            "degraded": True,
        }
    if sem_ok and not kw_ok:
        return sem_items[(page - 1) * limit : page * limit], len(sem_items), {
            "mode": "semantic_fallback",
            "degraded": True,
        }

    # Combine via Reciprocal Rank Fusion without comparing raw disparate scores
    kw_ids = [item["id"] for item in kw_items]
    sem_ids = [item["id"] for item in sem_items]
    fused = reciprocal_rank_fusion([kw_ids, sem_ids], k=cfg.rrf_k, weights=[1.0, 1.0])

    doc_map: dict[str, dict[str, Any]] = {}
    for item in sem_items:
        doc_map[item["id"]] = dict(item)
    for item in kw_items:
        doc_map[item["id"]] = {**doc_map.get(item["id"], {}), **item}

    merged: list[dict[str, Any]] = []
    for lid, rrf_score in fused:
        doc = doc_map.get(lid)
        if doc is None:
            continue
        doc["rrf_score"] = round(rrf_score, 6)
        merged.append(doc)

    total = len(merged)
    paged = merged[(page - 1) * limit : page * limit]
    return paged, total, {
        "mode": "hybrid_rrf",
        "rrf_k": cfg.rrf_k,
        "keyword_candidates": len(kw_items),
        "semantic_candidates": len(sem_items),
        "degraded": False,
    }


async def get_similar_listings(
    db: AsyncSession, listing_id: str, *, limit: int = 8
) -> list[dict[str, Any]]:
    source = await db.scalar(
        select(Listing).where(Listing.id == listing_id, Listing.deleted_at.is_(None))
    )
    if source is None:
        raise NotFoundError("LISTING_NOT_FOUND", "Listing not found.")

    provider = get_text_provider()
    ck = _cache_key(
        "similar",
        {"id": listing_id, "lim": limit, "model": provider.model, "ver": provider.model_version},
    )
    cached = await _cache_get(ck)
    if cached is not None:
        return cached

    emb = await get_text_embedding(db, listing_id)
    if emb is None or emb.embedding_status != "ready":
        # Compute query vector on the fly without failing if background job hasn't run yet
        category = await db.get(Category, source.category_id)
        query_vec = await provider.embed_text(build_listing_source_text(source, category))
        emb_model, emb_ver = provider.model, provider.model_version
    else:
        query_vec = list(emb.embedding)
        emb_model, emb_ver = emb.embedding_model, emb.model_version

    candidates = await search_text_vectors(
        db,
        query_vec=query_vec,
        model=emb_model,
        model_version=emb_ver,
        metric=get_embedding_config().distance_metric,
        limit=limit * 3,
        allowed_statuses=("active",),  # exclude sold/expired/rejected/reserved by default
        exclude_listing_id=listing_id,
    )
    docs = await _hydrate_listings(db, candidates, score_key="similarity_score")

    # Apply business relevance bonuses (same category, brand, comparable price)
    src_price = float(source.price_bdt) if source.price_bdt else 0.0
    for doc in docs:
        bonus = 0.0
        if doc["category_id"] == source.category_id:
            bonus += 0.15
        if source.brand and doc.get("brand") and doc["brand"].lower() == source.brand.lower():
            bonus += 0.10
        doc_price = float(doc.get("price_bdt") or 0.0)
        if src_price > 0 and doc_price > 0:
            ratio = abs(doc_price - src_price) / max(src_price, doc_price)
            if ratio <= 0.35:
                bonus += 0.08
        doc["similarity_score"] = round(min(1.0, doc["similarity_score"] + bonus), 4)

    docs.sort(key=lambda d: d["similarity_score"], reverse=True)
    result = docs[:limit]
    await _cache_set(ck, result, ttl_seconds=180)
    return result


async def search_by_image(
    db: AsyncSession,
    *,
    raw_bytes: bytes,
    category_id: str | None = None,
    limit: int = 12,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cfg = get_embedding_config()
    if not cfg.image_enabled:
        return [], {"mode": "image_disabled"}

    settings = get_settings()
    if not raw_bytes:
        raise ValidationAppError("MEDIA_EMPTY", "Uploaded image is empty.")
    if len(raw_bytes) > settings.media_max_bytes:
        raise ValidationAppError(
            "MEDIA_TOO_LARGE", f"Image exceeds max size of {settings.media_max_bytes} bytes."
        )

    # Strict magic-byte validation via Pillow (never trust Content-Type header alone)
    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            if (img.format or "").upper() not in ALLOWED_IMAGE_FORMATS:
                raise ValidationAppError("MEDIA_INVALID_FILE", "Only JPEG, PNG, and WebP images are supported.")
    except ValidationAppError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValidationAppError("MEDIA_INVALID_FILE", "Invalid image file.") from exc

    t0 = time.monotonic()
    provider = get_image_provider()
    query_vec = await provider.embed_image(raw_bytes)
    ranked = await search_image_vectors(
        db,
        query_vec=query_vec,
        model=provider.model,
        model_version=provider.model_version,
        metric=cfg.distance_metric,
        limit=limit,
        allowed_statuses=PUBLIC_SEARCH_STATUSES,
        category_id=category_id,
    )
    items = await _hydrate_listings(db, ranked, score_key="image_similarity_score")
    latency_ms = int((time.monotonic() - t0) * 1000)
    _metrics_state["latencies_ms"].append(latency_ms)
    return items, {
        "mode": "image_similarity",
        "model": provider.model,
        "dimension": provider.dimension,
        "latency_ms": latency_ms,
    }


async def detect_duplicate_risk(
    db: AsyncSession, listing_id: str, *, persist_signal: bool = False
) -> dict[str, Any]:
    """Multi-signal duplicate detection. Flags moderation queue; NEVER auto-deletes listings."""
    target = await db.scalar(
        select(Listing).where(Listing.id == listing_id, Listing.deleted_at.is_(None))
    )
    if target is None:
        return {"listing_id": listing_id, "risk_level": "low", "score": 0.0, "matches": []}

    t_emb = await get_text_embedding(db, listing_id)
    if t_emb is None:
        return {"listing_id": listing_id, "risk_level": "low", "score": 0.0, "matches": []}

    text_neighbors = await search_text_vectors(
        db,
        query_vec=list(t_emb.embedding),
        model=t_emb.embedding_model,
        model_version=t_emb.model_version,
        limit=10,
        allowed_statuses=("active", "reserved", "pending"),
        exclude_listing_id=listing_id,
    )

    # Gather target image embeddings & dHashes
    target_img_embs = (
        await db.scalars(
            select(ListingImageEmbedding).where(ListingImageEmbedding.listing_id == listing_id)
        )
    ).all()
    target_media_ids = [img.media_id for img in target.images]
    target_phashes = (
        [
            m.phash
            for m in (
                await db.scalars(select(MediaAsset).where(MediaAsset.id.in_(target_media_ids)))
            ).all()
        ]
        if target_media_ids
        else []
    )
    target_tokens = set(re.findall(r"[\w\u0980-\u09FF]+", target.title.lower()))
    target_price = float(target.price_bdt) if target.price_bdt else 0.0

    best_score = 0.0
    best_level = "low"
    best_reasons: list[str] = []
    matches: list[dict[str, Any]] = []

    for other_id, text_sim in text_neighbors:
        other = await db.get(Listing, other_id)
        if other is None:
            continue
        other_img_embs = (
            await db.scalars(
                select(ListingImageEmbedding).where(ListingImageEmbedding.listing_id == other_id)
            )
        ).all()
        max_img_sim = 0.0
        for te in target_img_embs:
            for oe in other_img_embs:
                if te.embedding_model == oe.embedding_model:
                    max_img_sim = max(
                        max_img_sim, cosine_similarity(list(te.embedding), list(oe.embedding))
                    )

        other_media_ids = [img.media_id for img in other.images]
        other_phashes = (
            [
                m.phash
                for m in (
                    await db.scalars(select(MediaAsset).where(MediaAsset.id.in_(other_media_ids)))
                ).all()
            ]
            if other_media_ids
            else []
        )
        min_dhash = 64
        for tp in target_phashes:
            for op in other_phashes:
                min_dhash = min(min_dhash, _hamming_distance_hex(tp, op))

        other_tokens = set(re.findall(r"[\w\u0980-\u09FF]+", other.title.lower()))
        union_len = len(target_tokens | other_tokens) or 1
        title_overlap = len(target_tokens & other_tokens) / union_len

        other_price = float(other.price_bdt) if other.price_bdt else 0.0
        price_ratio = (
            abs(target_price - other_price) / max(target_price, other_price)
            if target_price > 0 and other_price > 0
            else 1.0
        )

        score, level, reasons = compute_duplicate_risk_score(
            text_sim=text_sim,
            image_sim=max_img_sim,
            min_dhash_dist=min_dhash,
            same_seller=(target.seller_id == other.seller_id),
            price_ratio=price_ratio,
            title_overlap=title_overlap,
        )
        if level in ("medium", "high"):
            matches.append(
                {
                    "listing_id": other_id,
                    "title": other.title,
                    "score": score,
                    "risk_level": level,
                    "reasons": reasons,
                }
            )
        if score > best_score:
            best_score, best_level, best_reasons = score, level, reasons

    if persist_signal and best_level in ("medium", "high"):
        existing_signal = await db.scalar(
            select(FraudSignal).where(
                FraudSignal.listing_id == listing_id,
                FraudSignal.signal_type == "vector_duplicate",
                FraudSignal.status == "open",
            )
        )
        if existing_signal is None:
            db.add(
                FraudSignal(
                    listing_id=listing_id,
                    signal_type="vector_duplicate",
                    risk_score=best_score,
                    reason="; ".join(best_reasons)[:500] or "Potential duplicate listing",
                    status="open",
                )
            )
            await db.commit()

    return {
        "listing_id": listing_id,
        "risk_level": best_level,
        "score": best_score,
        "matches": matches[:5],
    }


async def get_trending_recommendations(db: AsyncSession, *, limit: int = 12) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(Listing)
            .where(Listing.status == "active", Listing.deleted_at.is_(None))
            .order_by((Listing.views_count + Listing.favorites_count * 3).desc(), Listing.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [serialize_listing(r, include_private=False) for r in rows]


async def get_nearby_recommendations(
    db: AsyncSession,
    *,
    district_id: str | None = None,
    division_id: str | None = None,
    limit: int = 12,
) -> list[dict[str, Any]]:
    stmt = (
        select(Listing)
        .join(ListingLocation, ListingLocation.listing_id == Listing.id)
        .where(Listing.status == "active", Listing.deleted_at.is_(None))
    )
    if district_id:
        stmt = stmt.where(ListingLocation.district_id == district_id)
    elif division_id:
        stmt = stmt.where(ListingLocation.division_id == division_id)
    rows = (
        await db.scalars(stmt.order_by(Listing.published_at.desc(), Listing.created_at.desc()).limit(limit))
    ).all()
    return [serialize_listing(r, include_private=False) for r in rows]


async def get_personalized_recommendations(
    db: AsyncSession, *, user_id: str | None, limit: int = 12
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cfg = get_embedding_config()
    if not user_id or not cfg.personalized_enabled:
        return await get_trending_recommendations(db, limit=limit), {"strategy": "cold_start_trending"}

    provider = get_text_provider()
    ck = _cache_key(
        "personalized",
        {"uid": user_id, "lim": limit, "model": provider.model, "ver": provider.model_version},
    )
    cached = await _cache_get(ck)
    if cached is not None:
        return cached, {"strategy": "personalized_vector", "cached": True}

    fav_ids = list(
        (await db.scalars(select(Favorite.listing_id).where(Favorite.user_id == user_id))).all()
    )
    offer_ids = list(
        (await db.scalars(select(Offer.listing_id).where(Offer.buyer_id == user_id))).all()
    )

    weights_by_listing: dict[str, float] = {}
    for lid in fav_ids:
        weights_by_listing[lid] = max(weights_by_listing.get(lid, 0.0), INTEREST_WEIGHTS["favorite"])
    for lid in offer_ids:
        weights_by_listing[lid] = max(weights_by_listing.get(lid, 0.0), INTEREST_WEIGHTS["offer"])

    if not weights_by_listing:
        items = await get_trending_recommendations(db, limit=limit)
        return items, {"strategy": "cold_start_trending", "cached": False}

    emb_rows = (
        await db.scalars(
            select(ListingTextEmbedding).where(
                ListingTextEmbedding.listing_id.in_(list(weights_by_listing.keys())),
                ListingTextEmbedding.embedding_model == provider.model,
                ListingTextEmbedding.model_version == provider.model_version,
                ListingTextEmbedding.embedding_status == "ready",
            )
        )
    ).all()
    weighted_vecs = [(list(r.embedding), weights_by_listing[r.listing_id]) for r in emb_rows]
    centroid = compute_weighted_centroid(weighted_vecs, DEFAULT_TEXT_EMBEDDING_DIM)
    if centroid is None:
        items = await get_trending_recommendations(db, limit=limit)
        return items, {"strategy": "cold_start_trending", "cached": False}

    await upsert_user_interest_embedding(
        db,
        user_id=user_id,
        embedding=centroid,
        model=provider.model,
        model_version=provider.model_version,
    )
    await db.commit()

    ranked = await search_text_vectors(
        db,
        query_vec=centroid,
        model=provider.model,
        model_version=provider.model_version,
        metric=cfg.distance_metric,
        limit=limit + len(fav_ids),
        allowed_statuses=("active",),
    )
    # Prefer discovering new items (exclude already-favorited items when enough alternatives exist)
    fav_set = set(fav_ids)
    filtered = [(lid, sc) for lid, sc in ranked if lid not in fav_set]
    chosen = filtered[:limit] if len(filtered) >= min(limit, 3) else ranked[:limit]
    items = await _hydrate_listings(db, chosen, score_key="recommendation_score")
    await _cache_set(ck, items, ttl_seconds=120)
    return items, {
        "strategy": "personalized_vector",
        "signals_used": len(weighted_vecs),
        "cached": False,
    }


async def reindex_embeddings(
    db: AsyncSession,
    *,
    actor: User,
    category_id: str | None = None,
    retry_failed_only: bool = False,
) -> dict[str, Any]:
    if retry_failed_only:
        failed_ids = list(
            (
                await db.scalars(
                    select(EmbeddingJob.entity_id)
                    .where(
                        EmbeddingJob.entity_type == "listing_text",
                        EmbeddingJob.job_status == "failed",
                    )
                    .distinct()
                )
            ).all()
        )
        target_ids = failed_ids
    else:
        stmt = select(Listing.id).where(
            Listing.deleted_at.is_(None),
            Listing.status.in_(PUBLIC_SEARCH_STATUSES),
        )
        if category_id:
            stmt = stmt.where(Listing.category_id == category_id)
        target_ids = list((await db.scalars(stmt)).all())

    ready_count = 0
    failed_count = 0
    images_count = 0
    for lid in target_ids:
        res = await embed_listing_text(db, lid, force=True)
        if res.get("status") == "ready":
            ready_count += 1
        elif res.get("status") == "failed":
            failed_count += 1
        img_res = await embed_listing_images(db, lid, force=False)
        images_count += int(img_res.get("images_indexed") or 0)

    await record_audit(
        db,
        actor=actor,
        action="embeddings.reindex",
        resource_type="embeddings",
        resource_id=category_id or "all",
        after_state={
            "targeted": len(target_ids),
            "ready": ready_count,
            "failed": failed_count,
            "images_indexed": images_count,
            "retry_failed_only": retry_failed_only,
        },
    )
    await db.commit()
    return {
        "targeted": len(target_ids),
        "ready": ready_count,
        "failed": failed_count,
        "images_indexed": images_count,
        "paused": is_embeddings_paused(),
    }


async def list_embedding_jobs(db: AsyncSession, *, limit: int = 50) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(EmbeddingJob).order_by(EmbeddingJob.created_at.desc()).limit(limit)
        )
    ).all()
    return [
        {
            "id": r.id,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "job_status": r.job_status,
            "retry_count": r.retry_count,
            "error_message": r.error_message,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


async def get_embedding_metrics(db: AsyncSession) -> dict[str, Any]:
    provider = get_text_provider()
    img_provider = get_image_provider()
    cfg = get_embedding_config()
    total_active = (
        await db.scalar(
            select(func.count())
            .select_from(Listing)
            .where(Listing.deleted_at.is_(None), Listing.status.in_(PUBLIC_SEARCH_STATUSES))
        )
    ) or 0
    text_emb_count = (
        await db.scalar(
            select(func.count())
            .select_from(ListingTextEmbedding)
            .where(ListingTextEmbedding.embedding_status == "ready")
        )
    ) or 0
    image_emb_count = (
        await db.scalar(
            select(func.count())
            .select_from(ListingImageEmbedding)
            .where(ListingImageEmbedding.embedding_status == "ready")
        )
    ) or 0
    pending_jobs = (
        await db.scalar(
            select(func.count())
            .select_from(EmbeddingJob)
            .where(EmbeddingJob.job_status.in_(("pending", "running")))
        )
    ) or 0
    failed_jobs = (
        await db.scalar(
            select(func.count())
            .select_from(EmbeddingJob)
            .where(EmbeddingJob.job_status == "failed")
        )
    ) or 0
    dup_alerts = (
        await db.scalar(
            select(func.count())
            .select_from(FraudSignal)
            .where(FraudSignal.signal_type == "vector_duplicate", FraudSignal.status == "open")
        )
    ) or 0

    lats = sorted(_metrics_state["latencies_ms"])
    avg_lat = round(sum(lats) / len(lats), 1) if lats else 0.0
    p95_lat = float(lats[int(len(lats) * 0.95) - 1]) if len(lats) >= 2 else (float(lats[0]) if lats else 0.0)
    total_lookups = _metrics_state["cache_hits"] + _metrics_state["cache_misses"]
    hit_rate = round(_metrics_state["cache_hits"] / total_lookups, 3) if total_lookups else 0.0

    bind = db.get_bind()
    is_pg = bind is not None and bind.dialect.name == "postgresql"
    return {
        "total_public_listings": total_active,
        "text_embeddings_count": text_emb_count,
        "image_embeddings_count": image_emb_count,
        "pending_jobs": pending_jobs,
        "failed_jobs": failed_jobs,
        "duplicate_alerts_open": dup_alerts,
        "provider": provider.name,
        "model": provider.model,
        "model_version": provider.model_version,
        "text_dimension": provider.dimension,
        "image_model": img_provider.model,
        "image_dimension": img_provider.dimension,
        "distance_metric": cfg.distance_metric,
        "rrf_k": cfg.rrf_k,
        "index_type": "pgvector HNSW (vector_cosine_ops)" if is_pg else "exact_python_fallback (sqlite)",
        "paused": is_embeddings_paused(),
        "avg_latency_ms": avg_lat,
        "p95_latency_ms": p95_lat,
        "embedding_requests": _metrics_state["embedding_requests"],
        "embedding_failures": _metrics_state["embedding_failures"],
        "estimated_tokens": _metrics_state["estimated_tokens"],
        "estimated_cost_usd": round(_metrics_state["estimated_cost_usd"], 6),
        "search_requests": _metrics_state["search_requests"],
        "cache_hit_rate": hit_rate,
        "cache_backend": get_cache().name,
    }
