import io

from httpx import AsyncClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.ai.models import AIUsage
from app.modules.ai.providers import AIProvider, ProviderResult, scrub_pii
from app.modules.ai.service import set_provider_override
from tests.conftest import grant_role, register_and_get_headers


class _FailingProvider(AIProvider):
    name = "gemini"
    model = "mock-fail"

    async def generate_ad_draft(self, *, hints: str, lang: str, category_names: list[str]) -> ProviderResult:
        raise TimeoutError("Simulated upstream LLM timeout")

    async def parse_search_query(self, *, query: str, lang: str) -> ProviderResult:
        raise TimeoutError("Simulated upstream LLM timeout")

    async def support_reply(
        self, *, message: str, lang: str, kb_snippets: list[dict[str, str]]
    ) -> ProviderResult:
        raise TimeoutError("Simulated upstream LLM timeout")


def _jpeg(w: int, h: int, color=(20, 160, 110)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="JPEG")
    return buf.getvalue()


async def test_pii_scrubbing_and_ai_ad_generator_with_provider_fallback(client: AsyncClient) -> None:
    scrubbed = scrub_pii("Call me 01712345678 or mail test@example.com NID 1234567890123")
    assert "01712345678" not in scrubbed
    assert "test@example.com" not in scrubbed
    assert "1234567890123" not in scrubbed

    headers, _ = await register_and_get_headers(client, email="ai@example.com", phone="01788880001")

    # Simulate external provider timeout -> must fall back gracefully without 500
    set_provider_override(_FailingProvider())
    try:
        resp = await client.post(
            "/api/v1/ai/ad-generator",
            headers=headers,
            json={"hints": "Apple iPhone 15 Pro call 01712345678", "lang": "en"},
        )
        assert resp.status_code == 200
        d = resp.json()["data"]
        assert d["requires_user_review"] is True
        assert d["suggested_category_slug"] == "mobiles"
        assert d["suggested_brand"] == "Apple"
        assert "01712345678" not in d["suggested_title"]
        assert d["_meta"]["fallback_used"] is True
        assert d["_meta"]["reason"] == "provider_error"
    finally:
        set_provider_override(None)


async def test_budget_cap_triggers_fallback_not_500(client: AsyncClient, db: AsyncSession) -> None:
    headers, _ = await register_and_get_headers(client, email="bud@example.com", phone="01788880002")

    class _MockPaidProvider(AIProvider):
        name = "openai"
        model = "gpt-mock"

        async def generate_ad_draft(self, *, hints: str, lang: str, category_names: list[str]) -> ProviderResult:
            raise AssertionError("Should not call paid provider when daily budget is exhausted")

        async def parse_search_query(self, *, query: str, lang: str) -> ProviderResult:
            raise AssertionError("Should not call paid provider when daily budget is exhausted")

        async def support_reply(
            self, *, message: str, lang: str, kb_snippets: list[dict[str, str]]
        ) -> ProviderResult:
            raise AssertionError("Should not call paid provider when daily budget is exhausted")

    # Seed spend >= daily cap
    from app.modules.ai.models import AIRequestLog

    req = AIRequestLog(
        user_id=None, feature="ad_gen", provider="openai", model="gpt-mock", status="ok"
    )
    db.add(req)
    await db.flush()
    db.add(
        AIUsage(
            request_id=req.id,
            feature="ad_gen",
            provider="openai",
            prompt_tokens=1000,
            completion_tokens=1000,
            estimated_cost_usd=get_settings().ai_daily_budget_usd + 1.0,
        )
    )
    await db.commit()

    set_provider_override(_MockPaidProvider())
    try:
        res = await client.post(
            "/api/v1/ai/search-assistant",
            headers=headers,
            json={"query": "used iphone under 40,000 bdt in dhaka", "lang": "en"},
        )
        assert res.status_code == 200
        pf = res.json()["data"]["parsed_filters"]
        assert pf["_meta"]["reason"] == "daily_budget_reached"
        assert pf["max_price_bdt"] == 40000
    finally:
        set_provider_override(None)


async def test_image_analysis_duplicate_detection_price_fraud_recs_and_bn_nl_search(
    client: AsyncClient, db: AsyncSession
) -> None:
    seller_h, _ = await register_and_get_headers(
        client, email="ais@example.com", phone="01788880003"
    )
    admin_h, admin_data = await register_and_get_headers(
        client, email="aia@example.com", phone="01788880004"
    )
    await grant_role(db, admin_data["user"]["id"], "admin")

    # Upload two identical images (exact duplicate dHash) + low-res dark image
    raw_img = _jpeg(800, 600, (120, 120, 120))
    u1 = (await client.post("/api/v1/media/upload", headers=seller_h, files={"file": ("a.jpg", raw_img, "image/jpeg")})).json()["data"]
    u2 = (await client.post("/api/v1/media/upload", headers=seller_h, files={"file": ("b.jpg", raw_img, "image/jpeg")})).json()["data"]
    low = (await client.post("/api/v1/media/upload", headers=seller_h, files={"file": ("c.jpg", _jpeg(200, 150, (10, 10, 10)), "image/jpeg")})).json()["data"]

    dup_check = (await client.post("/api/v1/ai/image-analysis", headers=seller_h, json={"media_id": u2["id"]})).json()["data"]
    assert u1["id"] in dup_check["duplicate_media_ids"]

    low_check = (await client.post("/api/v1/ai/image-analysis", headers=seller_h, json={"media_id": low["id"]})).json()["data"]
    assert low_check["is_low_resolution"] is True
    assert low_check["quality_score"] < 60

    # Seed comparable listings for price suggestion & fraud detection
    cats = (await client.get("/api/v1/categories")).json()["data"]
    mobiles = next(c for c in cats if c["slug"] == "mobiles")
    area = (await client.get("/api/v1/locations/resolve?lat=23.807&lon=90.369")).json()["data"]["area"]

    for price in (40000, 45000, 50000):
        r = await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": mobiles["id"],
                "title": f"Used iPhone {price}",
                "description": "Normal comparable phone listing in Mirpur.",
                "price_bdt": price,
                "condition": "used",
                "brand": "Apple",
                "area_id": area["id"],
                "submit_for_review": True,
            },
        )
        assert r.status_code == 201

    price_sug = (
        await client.post(
            "/api/v1/ai/price-suggestion",
            json={"category_id": mobiles["id"], "brand": "Apple", "condition": "used"},
        )
    ).json()["data"]
    assert price_sug["sample_size"] == 3
    assert price_sug["estimated_range"]["median_bdt"] == 45000

    # Suspicious listing: extreme low price + phishing keyword -> flagged for human review, NOT auto-banned
    scam = (
        await client.post(
            "/api/v1/listings",
            headers=seller_h,
            json={
                "category_id": mobiles["id"],
                "title": "iPhone cheap deal",
                "description": "Send advance bkash now at http://bit.ly/deal",
                "price_bdt": 5000,
                "condition": "used",
                "brand": "Apple",
                "area_id": area["id"],
                "media_ids": [u1["id"]],
                "submit_for_review": True,
            },
        )
    ).json()["data"]

    fraud_denied = await client.post(f"/api/v1/ai/fraud-check/{scam['id']}", headers=seller_h)
    assert fraud_denied.status_code == 403

    fraud = (await client.post(f"/api/v1/ai/fraud-check/{scam['id']}", headers=admin_h)).json()["data"]
    assert fraud["risk_level"] == "high"
    assert fraud["requires_human_review"] is True
    assert fraud["auto_action_taken"] is False

    # Bengali NL search with Bengali numerals ("ঢাকায় ৪০,০০০ টাকার নিচে ব্যবহৃত আইফোন")
    bn_nl = (
        await client.post(
            "/api/v1/ai/search-assistant",
            json={"query": "ঢাকায় ৪০,০০০ টাকার নিচে ব্যবহৃত আইফোন", "lang": "bn", "execute": True},
        )
    ).json()["data"]
    pf = bn_nl["parsed_filters"]
    assert pf["category_slug"] == "mobiles"
    assert pf["condition"] == "used"
    assert pf["max_price_bdt"] == 40000
    assert pf["location_hint"] == "Dhaka"

    # Recommendations (similar active listings)
    recs = (await client.get(f"/api/v1/ai/recommendations?listing_id={scam['id']}")).json()["data"]
    assert len(recs) >= 1
    assert all(item["id"] != scam["id"] for item in recs)

    # Admin AI usage RBAC
    assert (await client.get("/api/v1/admin/ai-usage", headers=seller_h)).status_code == 403
    usage = (await client.get("/api/v1/admin/ai-usage", headers=admin_h)).json()["data"]
    assert usage["total_calls"] >= 3


async def test_ai_support_chatbot_bilingual_and_human_escalation(client: AsyncClient) -> None:
    bn = await client.post(
        "/api/v1/ai/support-chat",
        json={"message": "কিভাবে ফ্রি বিজ্ঞাপন দিব?", "lang": "bn"},
    )
    assert bn.status_code == 200
    d_bn = bn.json()["data"]
    assert "posting_ads" in d_bn["citations"]
    assert d_bn["escalate_to_human"] is False

    esc = await client.post(
        "/api/v1/ai/support-chat",
        json={"message": "I got scammed and need a refund from a human agent", "lang": "en"},
    )
    assert esc.status_code == 200
    d_esc = esc.json()["data"]
    assert d_esc["escalate_to_human"] is True
    assert "human support" in d_esc["reply"].lower()
