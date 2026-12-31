import io

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import new_uuid, utcnow
from app.core.exceptions import ForbiddenError, NotFoundError, ValidationAppError
from app.core.storage import get_storage
from app.modules.media.models import MediaAsset

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_DIMENSION = 1600
THUMB_DIMENSION = 400


def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    """Compute a 64-bit difference hash (dHash) for duplicate image detection."""
    gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = list(gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata())
    bits = 0
    for row in range(hash_size):
        offset = row * (hash_size + 1)
        for col in range(hash_size):
            bits = (bits << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
    return f"{bits:016x}"


def _encode_webp(img: Image.Image, max_dim: int, quality: int) -> tuple[bytes, int, int]:
    copy = img.copy()
    copy.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    # Saving fresh WebP strips all EXIF / GPS / camera metadata for seller privacy
    copy.save(buf, format="WEBP", quality=quality, method=4)
    return buf.getvalue(), copy.width, copy.height


def serialize_media(asset: MediaAsset) -> dict:
    return {
        "id": asset.id,
        "owner_id": asset.owner_id,
        "mime_type": asset.mime_type,
        "size_bytes": asset.size_bytes,
        "width": asset.width,
        "height": asset.height,
        "public_url": asset.public_url,
        "thumb_url": asset.thumb_url,
        "phash": asset.phash,
        "status": asset.status,
    }


async def process_and_store_image(
    db: AsyncSession,
    *,
    owner_id: str,
    raw_bytes: bytes,
    filename: str | None = None,
) -> dict:
    settings = get_settings()
    if not raw_bytes:
        raise ValidationAppError("MEDIA_EMPTY", "Uploaded file is empty.")
    if len(raw_bytes) > settings.media_max_bytes:
        raise ValidationAppError(
            "MEDIA_TOO_LARGE", f"File exceeds max size of {settings.media_max_bytes} bytes."
        )

    # Strict magic-byte / decoder validation (never trust client Content-Type or filename)
    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            if fmt not in ALLOWED_FORMATS:
                raise ValidationAppError(
                    "MEDIA_INVALID_FILE", f"Unsupported image format: {fmt or 'unknown'}."
                )
            transposed = ImageOps.exif_transpose(img)
            rgb = transposed.convert("RGB")
            phash = compute_dhash(rgb)
            full_bytes, width, height = _encode_webp(rgb, MAX_DIMENSION, quality=82)
            thumb_bytes, _, _ = _encode_webp(rgb, THUMB_DIMENSION, quality=76)
    except ValidationAppError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValidationAppError(
            "MEDIA_INVALID_FILE", "File is not a valid JPEG, PNG, or WebP image."
        ) from exc

    asset_id = new_uuid()
    storage_key = f"listings/{owner_id}/{asset_id}.webp"
    thumb_key = f"listings/{owner_id}/{asset_id}_thumb.webp"

    storage = get_storage()
    public_url = storage.save_bytes(storage_key, full_bytes, "image/webp")
    thumb_url = storage.save_bytes(thumb_key, thumb_bytes, "image/webp")

    asset = MediaAsset(
        id=asset_id,
        owner_id=owner_id,
        original_filename=(filename or "")[:255] or None,
        mime_type="image/webp",
        size_bytes=len(full_bytes),
        width=width,
        height=height,
        storage_key=storage_key,
        thumb_key=thumb_key,
        public_url=public_url,
        thumb_url=thumb_url,
        phash=phash,
        status="ready",
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return serialize_media(asset)


async def delete_media_asset(db: AsyncSession, *, owner_id: str, asset_id: str) -> dict:
    asset = await db.get(MediaAsset, asset_id)
    if asset is None or asset.deleted_at is not None:
        raise NotFoundError("MEDIA_NOT_FOUND", "Media asset not found.")
    if asset.owner_id != owner_id:
        raise ForbiddenError("PERMISSION_DENIED", "You do not own this media asset.")
    storage = get_storage()
    storage.delete(asset.storage_key)
    storage.delete(asset.thumb_key)
    asset.deleted_at = utcnow()
    asset.status = "deleted"
    await db.commit()
    return {"deleted": True, "id": asset_id}
