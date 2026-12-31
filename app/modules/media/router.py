from fastapi import APIRouter, Depends, File, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db, new_uuid
from app.core.responses import envelope
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.media.service import delete_media_asset, process_and_store_image

router = APIRouter(prefix="/media", tags=["Media"])


class PresignRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(pattern=r"^image/(jpeg|png|webp)$")
    size_bytes: int = Field(gt=0, le=10 * 1024 * 1024)


@router.post("/presign")
async def presign_upload(
    payload: PresignRequest,
    request: Request,
    user: User = Depends(get_current_user),
) -> dict:
    """Issue upload intent for direct-to-object-storage (R2/S3) clients."""
    upload_id = new_uuid()
    ext = payload.content_type.split("/")[-1].replace("jpeg", "jpg")
    quarantine_key = f"tmp/uploads/{user.id}/{upload_id}.{ext}"
    return envelope(
        {
            "upload_id": upload_id,
            "quarantine_key": quarantine_key,
            "upload_url": f"/api/v1/media/upload",
            "method": "POST",
            "max_bytes": payload.size_bytes,
            "note": "Local dev backend processes uploads via multipart /media/upload; R2/S3 uses signed PUT URL.",
        },
        request=request,
    )


@router.post("/upload", status_code=201)
async def upload_image(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    raw = await file.read()
    data = await process_and_store_image(db, owner_id=user.id, raw_bytes=raw, filename=file.filename)
    return envelope(data, request=request)


@router.delete("/{asset_id}")
async def remove_media(
    asset_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return envelope(await delete_media_asset(db, owner_id=user.id, asset_id=asset_id), request=request)
