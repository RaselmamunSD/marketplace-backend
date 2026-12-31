import io

from httpx import AsyncClient
from PIL import Image

from tests.conftest import register_and_get_headers


def _make_jpeg_bytes(width: int = 800, height: int = 600, color=(16, 185, 129)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color)
    img.save(buf, format="JPEG")
    return buf.getvalue()


async def test_image_upload_webp_conversion_and_spoof_rejection(client: AsyncClient) -> None:
    h1, _ = await register_and_get_headers(client, email="u1@example.com", phone="01710000001")
    h2, _ = await register_and_get_headers(client, email="u2@example.com", phone="01710000002")

    # Spoofed PHP/HTML disguised as .jpg must be rejected by magic-byte decoder check
    spoof = await client.post(
        "/api/v1/media/upload",
        headers=h1,
        files={"file": ("evil.jpg", b"<?php echo 'pwn'; ?>", "image/jpeg")},
    )
    assert spoof.status_code == 422
    assert spoof.json()["error"]["code"] == "MEDIA_INVALID_FILE"

    # Valid JPEG is converted to WebP with thumbnail & perceptual hash
    ok = await client.post(
        "/api/v1/media/upload",
        headers=h1,
        files={"file": ("phone.jpg", _make_jpeg_bytes(), "image/jpeg")},
    )
    assert ok.status_code == 201
    asset = ok.json()["data"]
    assert asset["mime_type"] == "image/webp"
    assert asset["public_url"].endswith(".webp")
    assert asset["thumb_url"].endswith("_thumb.webp")
    assert len(asset["phash"]) == 16

    # IDOR check: user 2 cannot delete user 1's media asset
    idor = await client.delete(f"/api/v1/media/{asset['id']}", headers=h2)
    assert idor.status_code == 403

    deleted = await client.delete(f"/api/v1/media/{asset['id']}", headers=h1)
    assert deleted.status_code == 200
