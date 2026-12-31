import math
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.embeddings.models import (
    DEFAULT_IMAGE_EMBEDDING_DIM,
    DEFAULT_TEXT_EMBEDDING_DIM,
    PG_VECTOR,
    EmbeddingJob,
    ListingImageEmbedding,
    ListingTextEmbedding,
    UserInterestEmbedding,
)
from app.modules.listings.models import Listing, ListingLocation


def validate_vector_dim(vec: list[float], expected_dim: int) -> list[float]:
    cleaned = [float(x) for x in vec]
    if len(cleaned) != expected_dim:
        raise ValueError(f"Vector dimension mismatch: expected {expected_dim}, got {len(cleaned)}.")
    if any(not math.isfinite(x) for x in cleaned):
        raise ValueError("Vector contains non-finite values (NaN/Inf).")
    return cleaned


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (na * nb)))


def l2_distance(a: list[float], b: list[float]) -> float:
    return math.sqrt(sum((x - y) * (x - y) for x, y in zip(a, b, strict=False)))


def inner_product(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


def score_similarity(a: list[float], b: list[float], metric: str = "cosine") -> float:
    if metric == "l2":
        return 1.0 / (1.0 + l2_distance(a, b))
    if metric == "inner_product":
        return inner_product(a, b)
    return cosine_similarity(a, b)


def _is_pgvector_session(db: AsyncSession) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql" and PG_VECTOR is not None


def _pg_vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{float(x):.8f}" for x in vec) + "]"


async def get_text_embedding(db: AsyncSession, listing_id: str) -> ListingTextEmbedding | None:
    return await db.scalar(
        select(ListingTextEmbedding).where(ListingTextEmbedding.listing_id == listing_id)
    )


async def upsert_text_embedding(
    db: AsyncSession,
    *,
    listing_id: str,
    embedding: list[float],
    provider: str,
    model: str,
    model_version: str,
    source_text_hash: str,
    status: str = "ready",
) -> ListingTextEmbedding:
    vec = validate_vector_dim(embedding, DEFAULT_TEXT_EMBEDDING_DIM)
    existing = await get_text_embedding(db, listing_id)
    if existing is None:
        existing = ListingTextEmbedding(
            listing_id=listing_id,
            embedding=vec,
            embedding_provider=provider,
            embedding_model=model,
            model_version=model_version,
            source_text_hash=source_text_hash,
            embedding_status=status,
        )
        db.add(existing)
    else:
        existing.embedding = vec
        existing.embedding_provider = provider
        existing.embedding_model = model
        existing.model_version = model_version
        existing.source_text_hash = source_text_hash
        existing.embedding_status = status
    await db.flush()
    return existing


async def upsert_image_embedding(
    db: AsyncSession,
    *,
    listing_id: str,
    image_id: str,
    embedding: list[float],
    provider: str,
    model: str,
    model_version: str,
    source_image_hash: str,
    status: str = "ready",
) -> ListingImageEmbedding:
    vec = validate_vector_dim(embedding, DEFAULT_IMAGE_EMBEDDING_DIM)
    existing = await db.scalar(
        select(ListingImageEmbedding).where(ListingImageEmbedding.image_id == image_id)
    )
    if existing is None:
        existing = ListingImageEmbedding(
            listing_id=listing_id,
            image_id=image_id,
            embedding=vec,
            embedding_provider=provider,
            embedding_model=model,
            model_version=model_version,
            source_image_hash=source_image_hash,
            embedding_status=status,
        )
        db.add(existing)
    else:
        existing.listing_id = listing_id
        existing.embedding = vec
        existing.embedding_provider = provider
        existing.embedding_model = model
        existing.model_version = model_version
        existing.source_image_hash = source_image_hash
        existing.embedding_status = status
    await db.flush()
    return existing


async def delete_embeddings_for_listing(db: AsyncSession, listing_id: str) -> None:
    await db.execute(delete(ListingTextEmbedding).where(ListingTextEmbedding.listing_id == listing_id))
    await db.execute(delete(ListingImageEmbedding).where(ListingImageEmbedding.listing_id == listing_id))
    await db.flush()


async def upsert_user_interest_embedding(
    db: AsyncSession,
    *,
    user_id: str,
    embedding: list[float],
    model: str,
    model_version: str,
) -> UserInterestEmbedding:
    vec = validate_vector_dim(embedding, DEFAULT_TEXT_EMBEDDING_DIM)
    existing = await db.scalar(
        select(UserInterestEmbedding).where(UserInterestEmbedding.user_id == user_id)
    )
    if existing is None:
        existing = UserInterestEmbedding(
            user_id=user_id,
            embedding=vec,
            embedding_model=model,
            model_version=model_version,
        )
        db.add(existing)
    else:
        existing.embedding = vec
        existing.embedding_model = model
        existing.model_version = model_version
    await db.flush()
    return existing


async def record_embedding_job(
    db: AsyncSession,
    *,
    entity_type: str,
    entity_id: str,
    job_status: str,
    retry_count: int = 0,
    error_message: str | None = None,
) -> EmbeddingJob:
    job = EmbeddingJob(
        entity_type=entity_type,
        entity_id=entity_id,
        job_status=job_status,
        retry_count=retry_count,
        error_message=(error_message or None)[:2000] if error_message else None,
    )
    db.add(job)
    await db.flush()
    return job


def _build_pg_distance_expr(metric: str) -> tuple[str, str]:
    if metric == "l2":
        return "e.embedding <-> CAST(:query_vec AS vector)", "1.0 / (1.0 + (e.embedding <-> CAST(:query_vec AS vector)))"
    if metric == "inner_product":
        return "e.embedding <#> CAST(:query_vec AS vector)", "-(e.embedding <#> CAST(:query_vec AS vector))"
    return "e.embedding <=> CAST(:query_vec AS vector)", "1.0 - (e.embedding <=> CAST(:query_vec AS vector))"


async def search_text_vectors(
    db: AsyncSession,
    *,
    query_vec: list[float],
    model: str,
    model_version: str,
    metric: str = "cosine",
    limit: int = 20,
    allowed_statuses: tuple[str, ...] = ("active", "reserved"),
    exclude_listing_id: str | None = None,
    category_id: str | None = None,
    division_id: str | None = None,
    district_id: str | None = None,
    area_id: str | None = None,
    condition: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
) -> list[tuple[str, float]]:
    """Return ordered list of `(listing_id, similarity_score)` filtered to public listings.

    Never mixes different models/versions in the same similarity space.
    Uses parameterized pgvector SQL on PostgreSQL and exact Python math on SQLite tests.
    """
    vec = validate_vector_dim(query_vec, DEFAULT_TEXT_EMBEDDING_DIM)

    if _is_pgvector_session(db):
        order_expr, sim_expr = _build_pg_distance_expr(metric)
        clauses = [
            "l.deleted_at IS NULL",
            "e.embedding_status = 'ready'",
            "e.embedding_model = :model",
            "e.model_version = :model_version",
            "l.status = ANY(:statuses)",
        ]
        params: dict[str, Any] = {
            "query_vec": _pg_vector_literal(vec),
            "model": model,
            "model_version": model_version,
            "statuses": list(allowed_statuses),
            "lim": limit,
        }
        if exclude_listing_id:
            clauses.append("l.id <> :exclude_id")
            params["exclude_id"] = exclude_listing_id
        if category_id:
            clauses.append("l.category_id = :category_id")
            params["category_id"] = category_id
        if condition:
            clauses.append("l.condition = :condition")
            params["condition"] = condition
        if min_price is not None:
            clauses.append("l.price_bdt >= :min_price")
            params["min_price"] = min_price
        if max_price is not None:
            clauses.append("l.price_bdt <= :max_price")
            params["max_price"] = max_price
        loc_join = ""
        if division_id or district_id or area_id:
            loc_join = "JOIN listing_locations loc ON loc.listing_id = l.id"
            if division_id:
                clauses.append("loc.division_id = :division_id")
                params["division_id"] = division_id
            if district_id:
                clauses.append("loc.district_id = :district_id")
                params["district_id"] = district_id
            if area_id:
                clauses.append("loc.area_id = :area_id")
                params["area_id"] = area_id

        sql = text(
            f"""
            SELECT e.listing_id, {sim_expr} AS similarity
            FROM listing_text_embeddings e
            JOIN listings l ON l.id = e.listing_id
            {loc_join}
            WHERE {' AND '.join(clauses)}
            ORDER BY {order_expr} ASC
            LIMIT :lim
            """
        )
        rows = (await db.execute(sql, params)).all()
        return [(str(r[0]), float(r[1])) for r in rows]

    # SQLite / fallback exact vector scan with structured filtering
    stmt = (
        select(ListingTextEmbedding.listing_id, ListingTextEmbedding.embedding)
        .join(Listing, Listing.id == ListingTextEmbedding.listing_id)
        .where(
            Listing.deleted_at.is_(None),
            Listing.status.in_(allowed_statuses),
            ListingTextEmbedding.embedding_status == "ready",
            ListingTextEmbedding.embedding_model == model,
            ListingTextEmbedding.model_version == model_version,
        )
    )
    if exclude_listing_id:
        stmt = stmt.where(Listing.id != exclude_listing_id)
    if category_id:
        stmt = stmt.where(Listing.category_id == category_id)
    if condition:
        stmt = stmt.where(Listing.condition == condition)
    if min_price is not None:
        stmt = stmt.where(Listing.price_bdt >= min_price)
    if max_price is not None:
        stmt = stmt.where(Listing.price_bdt <= max_price)
    if division_id or district_id or area_id:
        stmt = stmt.join(ListingLocation, ListingLocation.listing_id == Listing.id)
        if division_id:
            stmt = stmt.where(ListingLocation.division_id == division_id)
        if district_id:
            stmt = stmt.where(ListingLocation.district_id == district_id)
        if area_id:
            stmt = stmt.where(ListingLocation.area_id == area_id)

    rows = (await db.execute(stmt)).all()
    scored = [(str(lid), score_similarity(vec, list(emb), metric)) for lid, emb in rows if emb]
    scored.sort(key=lambda item: item[1], reverse=True)
    return scored[:limit]


async def search_image_vectors(
    db: AsyncSession,
    *,
    query_vec: list[float],
    model: str,
    model_version: str,
    metric: str = "cosine",
    limit: int = 20,
    allowed_statuses: tuple[str, ...] = ("active", "reserved"),
    exclude_listing_id: str | None = None,
    category_id: str | None = None,
) -> list[tuple[str, float]]:
    """Search strictly inside the separate image embedding space (never compared to text)."""
    vec = validate_vector_dim(query_vec, DEFAULT_IMAGE_EMBEDDING_DIM)

    if _is_pgvector_session(db):
        order_expr, sim_expr = _build_pg_distance_expr(metric)
        clauses = [
            "l.deleted_at IS NULL",
            "e.embedding_status = 'ready'",
            "e.embedding_model = :model",
            "e.model_version = :model_version",
            "l.status = ANY(:statuses)",
        ]
        params: dict[str, Any] = {
            "query_vec": _pg_vector_literal(vec),
            "model": model,
            "model_version": model_version,
            "statuses": list(allowed_statuses),
            "lim": limit * 3,
        }
        if exclude_listing_id:
            clauses.append("l.id <> :exclude_id")
            params["exclude_id"] = exclude_listing_id
        if category_id:
            clauses.append("l.category_id = :category_id")
            params["category_id"] = category_id

        sql = text(
            f"""
            SELECT e.listing_id, {sim_expr} AS similarity
            FROM listing_image_embeddings e
            JOIN listings l ON l.id = e.listing_id
            WHERE {' AND '.join(clauses)}
            ORDER BY {order_expr} ASC
            LIMIT :lim
            """
        )
        rows = (await db.execute(sql, params)).all()
    else:
        stmt = (
            select(ListingImageEmbedding.listing_id, ListingImageEmbedding.embedding)
            .join(Listing, Listing.id == ListingImageEmbedding.listing_id)
            .where(
                Listing.deleted_at.is_(None),
                Listing.status.in_(allowed_statuses),
                ListingImageEmbedding.embedding_status == "ready",
                ListingImageEmbedding.embedding_model == model,
                ListingImageEmbedding.model_version == model_version,
            )
        )
        if exclude_listing_id:
            stmt = stmt.where(Listing.id != exclude_listing_id)
        if category_id:
            stmt = stmt.where(Listing.category_id == category_id)
        raw = (await db.execute(stmt)).all()
        rows = [(str(lid), score_similarity(vec, list(emb), metric)) for lid, emb in raw if emb]
        rows.sort(key=lambda item: item[1], reverse=True)

    # Deduplicate by listing_id keeping the strongest matching image per listing
    best: dict[str, float] = {}
    for lid, sim in rows:
        sid = str(lid)
        sval = float(sim)
        if sid not in best or sval > best[sid]:
            best[sid] = sval
    ranked = sorted(best.items(), key=lambda item: item[1], reverse=True)
    return ranked[:limit]
