from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.modules.categories.models import Category
from app.modules.listings.models import Listing
from app.modules.listings.service import serialize_listing
from app.modules.search.adapters import (
    LocalSearchAdapter,
    MeilisearchAdapter,
    SearchEngineAdapter,
)
from app.modules.search.models import SavedSearch, SearchLog

_adapter: SearchEngineAdapter | None = None


def get_search_adapter() -> SearchEngineAdapter:
    global _adapter
    if _adapter is None:
        settings = get_settings()
        if settings.search_engine == "meilisearch" and settings.meilisearch_url:
            _adapter = MeilisearchAdapter(
                base_url=settings.meilisearch_url,
                api_key=settings.meilisearch_api_key,
                index_name=settings.meilisearch_index,
            )
        else:
            _adapter = LocalSearchAdapter()
    return _adapter


def reset_search_adapter(adapter: SearchEngineAdapter | None = None) -> None:
    global _adapter
    _adapter = adapter


async def sync_listing_to_index(db: AsyncSession, listing_id: str) -> None:
    adapter = get_search_adapter()
    listing = await db.scalar(
        select(Listing).where(Listing.id == listing_id).execution_options(populate_existing=True)
    )
    if listing is None or listing.deleted_at is not None or listing.status not in ("active", "reserved"):
        await adapter.delete_document(listing_id)
        return
    category = await db.get(Category, listing.category_id)
    doc = serialize_listing(listing, include_private=False)
    doc["category_name_en"] = category.name_en if category else ""
    doc["category_name_bn"] = category.name_bn if category else ""
    await adapter.upsert_document(doc)


async def execute_search(db: AsyncSession, params: dict) -> tuple[list[dict], int]:
    adapter = get_search_adapter()
    items, total = await adapter.search(params)
    query = (params.get("q") or "").strip()
    if query:
        db.add(SearchLog(query=query.lower()[:200], lang=params.get("lang") or "en", results_count=total))
        await db.commit()
    return items, total


async def get_trending_queries(db: AsyncSession, limit: int = 10) -> list[dict]:
    rows = (
        await db.execute(
            select(SearchLog.query, func.count(SearchLog.id).label("cnt"))
            .group_by(SearchLog.query)
            .order_by(func.count(SearchLog.id).desc())
            .limit(limit)
        )
    ).all()
    return [{"query": r[0], "count": r[1]} for r in rows]


async def list_saved_searches(db: AsyncSession, user_id: str) -> list[dict]:
    rows = (
        await db.scalars(
            select(SavedSearch)
            .where(SavedSearch.user_id == user_id)
            .order_by(SavedSearch.created_at.desc())
        )
    ).all()
    return [
        {
            "id": r.id,
            "label": r.label,
            "query_params": r.query_params,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


async def create_saved_search(
    db: AsyncSession, user_id: str, label: str, query_params: dict
) -> dict:
    row = SavedSearch(user_id=user_id, label=label, query_params=query_params)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return {
        "id": row.id,
        "label": row.label,
        "query_params": row.query_params,
        "created_at": row.created_at.isoformat(),
    }


async def delete_saved_search(db: AsyncSession, user_id: str, saved_id: str) -> dict:
    row = await db.scalar(
        select(SavedSearch).where(SavedSearch.id == saved_id, SavedSearch.user_id == user_id)
    )
    if row is None:
        raise NotFoundError("SAVED_SEARCH_NOT_FOUND", "Saved search not found.")
    await db.delete(row)
    await db.commit()
    return {"deleted": True}
