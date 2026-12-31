from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.responses import envelope
from app.modules.auth.dependencies import require_permission
from app.modules.auth.models import User
from app.modules.categories.schemas import (
    CategoryAttributeCreateRequest,
    CategoryCreateRequest,
    CategoryUpdateRequest,
)
from app.modules.categories.service import (
    add_category_attribute,
    create_category,
    get_category_attributes,
    list_category_tree,
    update_category,
)

router = APIRouter(prefix="/categories", tags=["Categories"])


@router.get("")
async def get_categories(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    return envelope(await list_category_tree(db), request=request)


@router.get("/{slug}/attributes")
async def read_category_attributes(
    slug: str, request: Request, db: AsyncSession = Depends(get_db)
) -> dict:
    return envelope(await get_category_attributes(db, slug), request=request)


@router.post("", status_code=201)
async def create_cat(
    payload: CategoryCreateRequest,
    request: Request,
    _admin: User = Depends(require_permission("categories:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await create_category(db, payload.model_dump()), request=request)


@router.patch("/{category_id}")
async def patch_cat(
    category_id: str,
    payload: CategoryUpdateRequest,
    request: Request,
    _admin: User = Depends(require_permission("categories:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await update_category(db, category_id, payload.model_dump(exclude_unset=True)),
        request=request,
    )


@router.post("/{category_id}/attributes", status_code=201)
async def create_cat_attr(
    category_id: str,
    payload: CategoryAttributeCreateRequest,
    request: Request,
    _admin: User = Depends(require_permission("categories:manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(
        await add_category_attribute(db, category_id, payload.model_dump()),
        request=request,
    )
