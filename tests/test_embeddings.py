import io
import math

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin.models import AuditLog
from app.modules.ai.models import FraudSignal
from app.modules.embeddings.interfaces import EmbeddingProvider
from app.modules.embeddings.models import DEFAULT_TEXT_EMBEDDING_DIM, ListingTextEmbedding
from app.modules.embeddings.repository import validate_vector_dim
from app.modules.embeddings.service import (
    build_listing_source_text,
    compute_duplicate_risk_score,
    compute_weighted_centroid,
    detect_duplicate_risk,
    embed_listing_text,
    invalidate_embedding_caches,
    reciprocal_rank_fusion,
    set_embeddings_paused,
    set_provider_overrides,
)
from app.modules.listings.models import Listing
from tests.conftest import grant_role, register_and_get_headers


def _make_jpeg(color: tuple[int, int, int], size: tuple[int, int] = (120, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG")
    return buf.getvalue()


class _BrokenEmbeddingProvider(EmbeddingProvider):
    name = "broken"
    model = "broken-v1"
    model_version = "v1"
    dimension = DEFAULT_TEXT_EMBEDDING_DIM

    async def embed_text(self, text: str) -> list[float]:
        raise RuntimeError("Simulated embedding provider outage")

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("Simulated embedding provider outage")


def test_unit_dim_validation_rrf_centroid_and_duplicate_scoring() -> None:
    with pytest.raises(ValueError, match="dimension mismatch"):
        validate_vector_dim([0.1, 0.2], 4)

    with pytest.raises(ValueError, match="non-finite"):
        validate_vector_dim([0.1, float("nan"), 0.3, 0.4], 4)

    fused = reciprocal_rank_fusion([["a", "b", "c"], ["b", "d", "a"]], k=60)
    assert fused[0][0] in ("a", "b")
    assert {item[0] for item in fused} == {"a", "b", "c", "d"}
    assert fused[0][1] > fused[-1][1]

    centroid = compute_weighted_centroid([([1.0, 0.0], 5.0), ([0.0, 1.0], 1.0)], dimension=2)
    assert centroid is not None
    assert math.isclose(math.sqrt(centroid[0] ** 2 + centroid[1] ** 2), 1.0, rel_tol=1e-6)
    assert centroid[0] > centroid[1]

    score, level, reasons = compute_duplicate_risk_score(
        text_sim=0.92,
        image_sim=0.97,
        min_dhash_dist=2,
        same_seller=True,
        price_ratio=0.01,
        title_overlap=0.9,
    )
    assert level == "high"
    assert score >= 0.85
    assert len(reasons) >= 3

    low_score, low_level, _ = compute_duplicate_risk_score(
        text_sim=0.45,
        image_sim=0.30,
        min_dhash_dist=28,
        same_seller=False,
        price_ratio=0.5,
        title_overlap=0.2,
    )
    assert low_level == "low"
    assert low_score < 0.40


async def test_source_text_excludes_pii_and_dedups_hash(
    client: AsyncClient, db: AsyncSession
) -> None:
    set_embeddings_paused(False)
    invalidate_embedding_caches()
    headers, _ = await register_and_get_headers(client, email="pii@example.com", phone="01755550001")
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]

    created = (
        await client.post(
            "/api/v1/listings",
            headers=headers,
            json={
                "category_id": mobiles["id"],
                "title": "Samsung Galaxy S23 Ultra",
                "description": "Call 01712345678 or email secret@mail.com NID 1234567890123",
                "price_bdt": 95000,
                "condition": "used",
                "brand": "Samsung",
                "model": "Galaxy S23 Ultra",
                "contact_phone": "01799998888",
                "exact_lat": 23.807123,
                "exact_lon": 90.369456,
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    listing = await db.get(Listing, created["id"])
    assert listing is not None
    src = build_listing_source_text(listing)
    assert "Samsung Galaxy S23 Ultra" in src
    assert "01712345678" not in src
    assert "01799998888" not in src
    assert "secret@mail.com" not in src
    assert "1234567890123" not in src
    assert "23.807123" not in src

    # Second embed call with unchanged content must skip cleanly
    res2 = await embed_listing_text(db, created["id"], force=False)
    assert res2["status"] == "skipped_unchanged"


async def test_semantic_hybrid_search_similar_recs_and_graceful_fallback(
    client: AsyncClient, db: AsyncSession
) -> None:
    set_embeddings_paused(False)
    invalidate_embedding_caches()
    seller_h, _ = await register_and_get_headers(
        client, email="semb@example.com", phone="01755550002"
    )
    buyer_h, _ = await register_and_get_headers(
        client, email="buyb@example.com", phone="01755550003"
    )
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    vehicles = next(c for c in cats if c["slug"] == "vehicles")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]

    phone_active = (
        await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": mobiles["id"],
                "title": "Used iPhone 13 Pro Camera Phone",
                "description": "ব্যবহৃত ভালো ক্যামেরার স্মার্টফোন ঢাকায়",
                "price_bdt": 68000,
                "condition": "used",
                "brand": "Apple",
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    phone_sold = (
        await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": mobiles["id"],
                "title": "iPhone 13 Sold Unit",
                "description": "Already sold smartphone",
                "price_bdt": 64000,
                "condition": "used",
                "brand": "Apple",
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
    ).json()["data"]
    await client.post(f"/api/v1/listings/{phone_sold['id']}/sold", headers=seller_h)

    phone_similar = (
        await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": mobiles["id"],
                "title": "Samsung Galaxy S23 Smartphone",
                "description": "Great camera mobile phone in Dhaka Mirpur",
                "price_bdt": 70000,
                "condition": "used",
                "brand": "Samsung",
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    bike = (
        await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": vehicles["id"],
                "title": "Yamaha FZ Motorcycle",
                "description": "Reliable commuter bike in Dhaka",
                "price_bdt": 185000,
                "condition": "used",
                "brand": "Yamaha",
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    # Bengali cross-lingual semantic query should surface phone listings above bike
    sem = await client.post(
        "/api/v1/search/semantic",
        json={"query": "ভালো ক্যামেরার মোবাইল ফোন", "mode": "semantic", "limit": 5},
    )
    assert sem.status_code == 200
    sem_items = sem.json()["data"]
    assert len(sem_items) >= 2
    assert sem_items[0]["category_id"] == mobiles["id"]
    assert all(i["id"] != phone_sold["id"] for i in sem_items)

    # Hybrid search via GET /api/v1/search?mode=hybrid returns RRF scores
    hyb = await client.get("/api/v1/search", params={"q": "iPhone camera", "mode": "hybrid"})
    assert hyb.status_code == 200
    hyb_body = hyb.json()
    assert hyb_body["meta"]["mode"] == "hybrid_rrf"
    assert hyb_body["data"][0]["id"] == phone_active["id"]
    assert "rrf_score" in hyb_body["data"][0]

    # Graceful degradation: if embedding provider crashes, hybrid falls back to keyword search
    invalidate_embedding_caches()
    set_provider_overrides(text_provider=_BrokenEmbeddingProvider())
    try:
        fb = await client.get("/api/v1/search", params={"q": "Yamaha", "mode": "hybrid"})
        assert fb.status_code == 200
        assert fb.json()["meta"]["mode"] == "keyword_fallback"
        assert fb.json()["meta"]["degraded"] is True
        assert fb.json()["data"][0]["id"] == bike["id"]
    finally:
        set_provider_overrides(text_provider=None)

    # Similar listings excludes self and sold item
    sim_resp = await client.get(f"/api/v1/listings/{phone_active['id']}/similar?limit=5")
    assert sim_resp.status_code == 200
    sim_ids = [i["id"] for i in sim_resp.json()["data"]]
    assert phone_active["id"] not in sim_ids
    assert phone_sold["id"] not in sim_ids
    assert phone_similar["id"] in sim_ids

    # Personalized cold-start -> trending fallback
    cold = await client.get("/api/v1/recommendations/personalized")
    assert cold.status_code == 200
    assert cold.json()["meta"]["strategy"] == "cold_start_trending"

    # Favorite a phone -> personalized vector recommendations
    await client.post(f"/api/v1/favorites/{phone_active['id']}", headers=buyer_h)
    pers = await client.get("/api/v1/recommendations/personalized", headers=buyer_h)
    assert pers.status_code == 200
    assert pers.json()["meta"]["strategy"] == "personalized_vector"
    assert len(pers.json()["data"]) >= 1

    # Trending & nearby endpoints
    assert (await client.get("/api/v1/recommendations/trending")).status_code == 200
    assert (await client.get("/api/v1/recommendations/nearby")).status_code == 200


async def test_image_similarity_duplicate_signal_and_admin_endpoints(
    client: AsyncClient, db: AsyncSession
) -> None:
    set_embeddings_paused(False)
    invalidate_embedding_caches()
    seller_h, _ = await register_and_get_headers(
        client, email="imgs@example.com", phone="01755550004"
    )
    admin_h, admin_data = await register_and_get_headers(
        client, email="imga@example.com", phone="01755550005"
    )
    await grant_role(db, admin_data["user"]["id"], "admin")

    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]

    emerald_img = _make_jpeg((16, 185, 129))
    red_img = _make_jpeg((220, 38, 38))
    m1 = (await client.post("/api/v1/media/upload", headers=seller_h, files={"file": ("e1.jpg", emerald_img, "image/jpeg")})).json()["data"]
    m2 = (await client.post("/api/v1/media/upload", headers=seller_h, files={"file": ("e2.jpg", emerald_img, "image/jpeg")})).json()["data"]
    m3 = (await client.post("/api/v1/media/upload", headers=seller_h, files={"file": ("r.jpg", red_img, "image/jpeg")})).json()["data"]

    l1 = (
        await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": mobiles["id"],
                "title": "Emerald Green Smartphone",
                "description": "Mint condition phone in Dhaka",
                "price_bdt": 30000,
                "condition": "used",
                "area_id": area["id"],
                "media_ids": [m1["id"]],
                "submit_for_review": True,
            },
        )
    ).json()["data"]
    l2 = (
        await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": mobiles["id"],
                "title": "Emerald Green Smartphone",
                "description": "Mint condition phone in Dhaka",
                "price_bdt": 30000,
                "condition": "used",
                "area_id": area["id"],
                "media_ids": [m2["id"]],
                "submit_for_review": True,
            },
        )
    ).json()["data"]
    l3 = (
        await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": mobiles["id"],
                "title": "Red Feature Phone",
                "description": "Simple red mobile phone",
                "price_bdt": 3500,
                "condition": "new",
                "area_id": area["id"],
                "media_ids": [m3["id"]],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    # Spoofed image must be rejected
    bad_img = await client.post(
        "/api/v1/search/image",
        files={"file": ("fake.jpg", b"not-an-image", "image/jpeg")},
    )
    assert bad_img.status_code == 422

    # Querying with emerald image ranks emerald listings above red listing
    img_res = await client.post(
        "/api/v1/search/image",
        files={"file": ("query.jpg", emerald_img, "image/jpeg")},
    )
    assert img_res.status_code == 200
    found = img_res.json()["data"]
    assert len(found) == 3
    assert {found[0]["id"], found[1]["id"]} == {l1["id"], l2["id"]}
    assert found[2]["id"] == l3["id"]

    # Multi-signal duplicate check flags high risk to FraudSignal, NEVER auto-deletes
    dup = await detect_duplicate_risk(db, l2["id"], persist_signal=True)
    assert dup["risk_level"] == "high"
    signals = (
        await db.scalars(select(FraudSignal).where(FraudSignal.listing_id == l2["id"]))
    ).all()
    assert len(signals) >= 1
    still_exists = await db.get(Listing, l2["id"])
    assert still_exists is not None and still_exists.deleted_at is None

    # Admin RBAC checks
    assert (await client.get("/api/v1/admin/embeddings/metrics", headers=seller_h)).status_code == 403
    assert (await client.get("/api/v1/admin/embeddings/jobs", headers=seller_h)).status_code == 403
    assert (await client.post("/api/v1/admin/embeddings/reindex", headers=seller_h, json={})).status_code == 403

    # Admin pause / resume / reindex / metrics / jobs + audit log
    paused = await client.post("/api/v1/admin/embeddings/pause", headers=admin_h, json={"paused": True})
    assert paused.status_code == 200 and paused.json()["data"]["paused"] is True
    await client.post("/api/v1/admin/embeddings/pause", headers=admin_h, json={"paused": False})

    reidx = await client.post("/api/v1/admin/embeddings/reindex", headers=admin_h, json={})
    assert reidx.status_code == 200
    assert reidx.json()["data"]["ready"] == 3

    metrics = await client.get("/api/v1/admin/embeddings/metrics", headers=admin_h)
    assert metrics.status_code == 200
    m = metrics.json()["data"]
    assert m["text_embeddings_count"] == 3
    assert m["image_embeddings_count"] == 3
    assert m["text_dimension"] == DEFAULT_TEXT_EMBEDDING_DIM

    jobs = await client.get("/api/v1/admin/embeddings/jobs", headers=admin_h)
    assert jobs.status_code == 200
    assert len(jobs.json()["data"]) >= 3

    audits = (
        await db.scalars(select(AuditLog).where(AuditLog.action == "embeddings.reindex"))
    ).all()
    assert len(audits) >= 1

    # Deleting a listing deletes its embedding row
    del_resp = await client.delete(f"/api/v1/listings/{l3['id']}", headers=seller_h)
    assert del_resp.status_code == 200
    gone_emb = await db.scalar(
        select(ListingTextEmbedding).where(ListingTextEmbedding.listing_id == l3["id"])
    )
    assert gone_emb is None
