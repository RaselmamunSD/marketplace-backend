import io
import math
import re
import time
from datetime import datetime, timezone

from PIL import Image, ImageStat
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.core.storage import get_storage
from app.modules.ai.models import AIRequestLog, AIUsage, FraudSignal
from app.modules.ai.providers import (
    AIProvider,
    DeterministicFallbackProvider,
    ProviderResult,
    build_provider,
)
from app.modules.categories.models import Category
from app.modules.listings.models import Favorite, Listing, ListingImage, ListingLocation
from app.modules.listings.service import serialize_listing
from app.modules.media.models import MediaAsset
from app.modules.search.service import execute_search

PHISHING_PATTERNS = (
    re.compile(r"bit\.ly|tinyurl\.com|free\s*gift|send\s*otp|advance\s*bkash", re.IGNORECASE),
    re.compile(r"অগ্রিম\s*বিকাশ|ওটিপি\s*দিন|লটারি", re.IGNORECASE),
)

_provider_override: AIProvider | None = None


def set_provider_override(provider: AIProvider | None) -> None:
    """Allow unit tests to inject mocked/failing providers cleanly."""
    global _provider_override
    _provider_override = provider


def _hamming_distance(hex_a: str, hex_b: str) -> int:
    try:
        return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()
    except ValueError:
        return 64


async def _today_spend_usd(db: AsyncSession) -> float:
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    val = await db.scalar(
        select(func.coalesce(func.sum(AIUsage.estimated_cost_usd), 0.0)).where(
            AIUsage.created_at >= today_start
        )
    )
    return float(val or 0.0)


async def _log_request(
    db: AsyncSession,
    *,
    user_id: str | None,
    feature: str,
    result: ProviderResult,
    status: str,
    fallback_used: bool,
    latency_ms: int,
    input_meta: dict,
) -> None:
    req_row = AIRequestLog(
        user_id=user_id,
        feature=feature,
        provider=result.provider,
        model=result.model,
        status=status,
        fallback_used=fallback_used,
        latency_ms=latency_ms,
        input_meta=input_meta,
        output_summary={"keys": sorted(result.data.keys())},
    )
    db.add(req_row)
    await db.flush()
    db.add(
        AIUsage(
            request_id=req_row.id,
            feature=feature,
            provider=result.provider,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            estimated_cost_usd=result.estimated_cost_usd,
        )
    )
    await db.commit()


async def _run_with_guardrails(
    db: AsyncSession,
    *,
    user_id: str | None,
    feature: str,
    input_meta: dict,
    invoke,
    fallback_invoke,
) -> dict:
    settings = get_settings()
    t0 = time.monotonic()
    fallback = DeterministicFallbackProvider()

    if not settings.ai_enabled:
        res = await fallback_invoke(fallback)
        await _log_request(
            db, user_id=user_id, feature=feature, result=res,
            status="fallback", fallback_used=True,
            latency_ms=int((time.monotonic() - t0) * 1000), input_meta=input_meta,
        )
        return {**res.data, "_meta": {"provider": res.provider, "model": res.model, "fallback_used": True, "reason": "ai_disabled"}}

    primary = _provider_override or build_provider(
        settings.ai_primary_provider,
        gemini_key=settings.gemini_api_key,
        gemini_model=settings.gemini_model,
        openai_key=settings.openai_api_key,
        openai_model=settings.openai_model,
        timeout=settings.ai_timeout_seconds,
    )

    if primary.name != "fallback":
        spend = await _today_spend_usd(db)
        if spend >= settings.ai_daily_budget_usd:
            res = await fallback_invoke(fallback)
            await _log_request(
                db, user_id=user_id, feature=feature, result=res,
                status="budget_cap", fallback_used=True,
                latency_ms=int((time.monotonic() - t0) * 1000), input_meta=input_meta,
            )
            return {**res.data, "_meta": {"provider": res.provider, "model": res.model, "fallback_used": True, "reason": "daily_budget_reached"}}

    try:
        res = await invoke(primary)
        used_fallback = primary.name == "fallback"
        await _log_request(
            db, user_id=user_id, feature=feature, result=res,
            status="fallback" if used_fallback else "ok",
            fallback_used=used_fallback,
            latency_ms=int((time.monotonic() - t0) * 1000), input_meta=input_meta,
        )
        return {**res.data, "_meta": {"provider": res.provider, "model": res.model, "fallback_used": used_fallback}}
    except Exception:
        res = await fallback_invoke(fallback)
        await _log_request(
            db, user_id=user_id, feature=feature, result=res,
            status="fallback", fallback_used=True,
            latency_ms=int((time.monotonic() - t0) * 1000), input_meta=input_meta,
        )
        return {**res.data, "_meta": {"provider": res.provider, "model": res.model, "fallback_used": True, "reason": "provider_error"}}


async def generate_ad_draft(
    db: AsyncSession, *, user_id: str, hints: str, lang: str, media_ids: list[str]
) -> dict:
    cats = (await db.scalars(select(Category).where(Category.is_active.is_(True)))).all()
    cat_names = [c.slug for c in cats if not c.is_regulated]
    return await _run_with_guardrails(
        db,
        user_id=user_id,
        feature="ad_gen",
        input_meta={"lang": lang, "media_count": len(media_ids)},
        invoke=lambda p: p.generate_ad_draft(hints=hints, lang=lang, category_names=cat_names),
        fallback_invoke=lambda p: p.generate_ad_draft(hints=hints, lang=lang, category_names=cat_names),
    )


async def analyze_image_quality(db: AsyncSession, *, user_id: str, media_id: str) -> dict:
    t0 = time.monotonic()
    asset = await db.get(MediaAsset, media_id)
    if asset is None or asset.deleted_at is not None:
        raise NotFoundError("MEDIA_NOT_FOUND", "Media asset not found.")

    raw = get_storage().read_bytes(asset.storage_key)
    with Image.open(io.BytesIO(raw)) as img:
        gray = img.convert("L")
        stat = ImageStat.Stat(gray)
        brightness = round(stat.mean[0], 1)
        contrast = round(stat.stddev[0], 1)
        width, height = img.size

    warnings: list[str] = []
    score = 100
    if width < 400 or height < 300:
        score -= 30
        warnings.append("Low resolution image; upload at least 800x600 for better results.")
    if brightness < 45:
        score -= 20
        warnings.append("Image appears dark; shoot in brighter natural light.")
    elif brightness > 235:
        score -= 10
        warnings.append("Image may be overexposed.")
    if contrast < 18:
        score -= 25
        warnings.append("Image may be blurry or low-contrast.")

    # Duplicate image detection via 64-bit dHash Hamming distance
    others = (
        await db.scalars(
            select(MediaAsset).where(MediaAsset.id != asset.id, MediaAsset.deleted_at.is_(None))
        )
    ).all()
    duplicate_ids = [o.id for o in others if _hamming_distance(asset.phash, o.phash) <= 6]
    if duplicate_ids:
        score -= 15
        warnings.append("Similar or duplicate image already exists in the marketplace.")

    data = {
        "media_id": asset.id,
        "width": width,
        "height": height,
        "brightness": brightness,
        "contrast": contrast,
        "quality_score": max(0, min(100, score)),
        "is_low_resolution": width < 400 or height < 300,
        "is_likely_blurry": contrast < 18,
        "duplicate_media_ids": duplicate_ids,
        "warnings": warnings,
        "authenticity_disclaimer": (
            "Image analysis evaluates technical quality and duplicate fingerprints only; "
            "it cannot authenticate product genuineness."
        ),
    }
    await _log_request(
        db,
        user_id=user_id,
        feature="image_analysis",
        result=ProviderResult(data, provider="local-vision", model="pillow-dhash-v1"),
        status="ok",
        fallback_used=False,
        latency_ms=int((time.monotonic() - t0) * 1000),
        input_meta={"media_id": media_id},
    )
    return data


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * p
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo)


async def suggest_price_range(
    db: AsyncSession,
    *,
    category_id: str,
    brand: str | None = None,
    condition: str | None = None,
    district_id: str | None = None,
) -> dict:
    stmt = select(Listing.price_bdt).where(
        Listing.category_id == category_id,
        Listing.status.in_(("active", "reserved", "sold")),
        Listing.price_bdt.is_not(None),
        Listing.deleted_at.is_(None),
    )
    if brand:
        stmt = stmt.where(Listing.brand.ilike(brand.strip()))
    if condition:
        stmt = stmt.where(Listing.condition == condition)
    if district_id:
        stmt = stmt.join(ListingLocation, ListingLocation.listing_id == Listing.id).where(
            ListingLocation.district_id == district_id
        )

    prices = sorted(float(p) for p in (await db.scalars(stmt)).all() if p is not None)
    if len(prices) < 2 and (brand or district_id):
        # Broaden to category + condition if narrow cohort is too small
        broad = select(Listing.price_bdt).where(
            Listing.category_id == category_id,
            Listing.status.in_(("active", "reserved", "sold")),
            Listing.price_bdt.is_not(None),
            Listing.deleted_at.is_(None),
        )
        prices = sorted(float(p) for p in (await db.scalars(broad)).all() if p is not None)

    if not prices:
        return {
            "currency": "BDT",
            "sample_size": 0,
            "confidence": "none",
            "estimated_range": None,
            "disclaimer": "Not enough comparable listings to estimate a market price range.",
        }

    return {
        "currency": "BDT",
        "sample_size": len(prices),
        "confidence": "high" if len(prices) >= 10 else "medium" if len(prices) >= 4 else "low",
        "estimated_range": {
            "min_bdt": round(prices[0], 0),
            "p25_bdt": round(_percentile(prices, 0.25), 0),
            "median_bdt": round(_percentile(prices, 0.50), 0),
            "p75_bdt": round(_percentile(prices, 0.75), 0),
            "max_bdt": round(prices[-1], 0),
        },
        "disclaimer": "Estimated range based on comparable listings — not a guaranteed market valuation.",
    }


async def evaluate_fraud_signals(db: AsyncSession, *, listing_id: str) -> dict:
    listing = await db.get(Listing, listing_id)
    if listing is None or listing.deleted_at is not None:
        raise NotFoundError("LISTING_NOT_FOUND", "Listing not found.")

    signals: list[tuple[str, float, str]] = []
    combined_text = f"{listing.title} {listing.description}"

    if any(pat.search(combined_text) for pat in PHISHING_PATTERNS):
        signals.append(("phishing_keyword", 0.65, "Contains suspicious link or advance-payment phrase."))

    if listing.price_bdt is not None:
        comp = await suggest_price_range(db, category_id=listing.category_id, brand=listing.brand)
        est = comp.get("estimated_range")
        if est and comp["sample_size"] >= 3 and float(listing.price_bdt) < est["median_bdt"] * 0.35:
            signals.append(
                (
                    "extreme_low_price",
                    0.55,
                    f"Price ({listing.price_bdt} BDT) is below 35% of comparable median ({est['median_bdt']} BDT).",
                )
            )

    # Duplicate image fingerprint check across other listings
    listing_media_ids = [img.media_id for img in listing.images]
    if listing_media_ids:
        my_assets = (
            await db.scalars(select(MediaAsset).where(MediaAsset.id.in_(listing_media_ids)))
        ).all()
        other_imgs = (
            await db.scalars(
                select(ListingImage.media_id).where(ListingImage.listing_id != listing.id)
            )
        ).all()
        if other_imgs:
            other_assets = (
                await db.scalars(select(MediaAsset).where(MediaAsset.id.in_(other_imgs)))
            ).all()
            if any(
                _hamming_distance(a.phash, b.phash) <= 6 for a in my_assets for b in other_assets
            ):
                signals.append(
                    ("duplicate_image", 0.50, "Image matches media used in another listing.")
                )

    risk_score = min(1.0, round(sum(s[1] for s in signals), 2))
    saved_signals = []
    for sig_type, score, reason in signals:
        row = FraudSignal(
            listing_id=listing.id, signal_type=sig_type, risk_score=score, reason=reason
        )
        db.add(row)
        saved_signals.append({"signal_type": sig_type, "risk_score": score, "reason": reason})
    await db.commit()

    return {
        "listing_id": listing.id,
        "risk_score": risk_score,
        "risk_level": "high" if risk_score >= 0.7 else "medium" if risk_score >= 0.4 else "low",
        "signals": saved_signals,
        "requires_human_review": risk_score >= 0.4,
        "auto_action_taken": False,
    }


async def get_recommendations(
    db: AsyncSession,
    *,
    listing_id: str | None = None,
    user_id: str | None = None,
    limit: int = 8,
) -> list[dict]:
    stmt = select(Listing).where(Listing.status == "active", Listing.deleted_at.is_(None))
    if listing_id:
        src = await db.get(Listing, listing_id)
        if src is not None:
            stmt = stmt.where(Listing.id != src.id, Listing.category_id == src.category_id)
    elif user_id:
        stmt = stmt.where(Listing.seller_id != user_id)
        fav_cat_ids = (
            await db.scalars(
                select(Listing.category_id)
                .join(Favorite, Favorite.listing_id == Listing.id)
                .where(Favorite.user_id == user_id)
            )
        ).all()
        if fav_cat_ids:
            stmt = stmt.where(Listing.category_id.in_(set(fav_cat_ids)))

    rows = (
        await db.scalars(stmt.order_by(Listing.views_count.desc(), Listing.created_at.desc()).limit(limit))
    ).all()
    return [serialize_listing(r) for r in rows]


async def natural_language_search(
    db: AsyncSession, *, user_id: str | None, query: str, lang: str, execute: bool
) -> dict:
    parsed = await _run_with_guardrails(
        db,
        user_id=user_id,
        feature="search_assist",
        input_meta={"lang": lang, "query_len": len(query)},
        invoke=lambda p: p.parse_search_query(query=query, lang=lang),
        fallback_invoke=lambda p: p.parse_search_query(query=query, lang=lang),
    )
    response: dict = {"parsed_filters": parsed}
    if execute:
        cat_id = None
        if parsed.get("category_slug"):
            cat = await db.scalar(select(Category).where(Category.slug == parsed["category_slug"]))
            cat_id = cat.id if cat else None
        items, total = await execute_search(
            db,
            {
                "q": parsed.get("keywords") or "",
                "lang": lang,
                "category_id": cat_id,
                "condition": parsed.get("condition"),
                "min_price": parsed.get("min_price_bdt"),
                "max_price": parsed.get("max_price_bdt"),
                "sort": "relevance",
                "page": 1,
                "limit": 20,
            },
        )
        response["results"] = items
        response["total"] = total
    return response


SUPPORT_KB: list[dict[str, str]] = [
    {
        "topic": "posting_ads",
        "keywords": "post ad free publish upload photo বিজ্ঞাপন দেওয়া ফ্রি আপলোড",
        "answer_en": "To post a free ad: log in, click 'Post Free Ad', pick a category and area, upload JPEG/PNG/WebP photos (auto-optimized to WebP with GPS EXIF stripped), enter details/price, and publish or save as draft.",
        "answer_bn": "ফ্রি বিজ্ঞাপন দিতে: লগইন করে 'ফ্রি বিজ্ঞাপন দিন'-এ ক্লিক করুন, ক্যাটাগরি ও এলাকা নির্বাচন করুন, ছবি আপলোড করুন (স্বয়ংক্রিয়ভাবে WebP অপটিমাইজ ও GPS তথ্য মুছে ফেলা হয়), দাম ও বিবরণ দিয়ে প্রকাশ করুন বা খসড়া সংরক্ষণ করুন।",
    },
    {
        "topic": "safety_tips",
        "keywords": "safe safety scam fraud advance bkash nagad নিরাপদ প্রতারণা অগ্রিম বিকাশ নগদ",
        "answer_en": "Stay safe: always meet in a well-lit public place, inspect the item before paying, and never send advance bKash/Nagad deposits or OTP codes to anyone. Use the Report button on suspicious ads.",
        "answer_bn": "নিরাপদ থাকতে: জনসমাগমপূর্ণ স্থানে দেখা করে পণ্য যাচাইয়ের পর টাকা দিন। কাউকে কখনোই অগ্রিম বিকাশ/নগদ টাকা বা OTP কোড দেবেন না। সন্দেহজনক বিজ্ঞাপনে 'রিপোর্ট করুন' বাটন ব্যবহার করুন।",
    },
    {
        "topic": "chat_and_offers",
        "keywords": "chat message offer negotiate bargain চ্যাট মেসেজ অফার দরদাম",
        "answer_en": "Open any listing and click 'Chat with Seller' to message in real time via WebSocket. You can send structured offers, accept/reject offers, mark read receipts, or block abusive users inside Messages.",
        "answer_bn": "যেকোনো বিজ্ঞাপনে গিয়ে 'বিক্রেতার সাথে চ্যাট করুন'-এ ক্লিক করলে রিয়েল-টাইম চ্যাট শুরু হবে। সেখানে সরাসরি দরদাম (অফার) পাঠানো, গ্রহণ/প্রত্যাখ্যান এবং প্রয়োজনে ব্লক করার সুবিধা আছে।",
    },
    {
        "topic": "privacy_location",
        "keywords": "privacy phone hide gps location delete account গোপনীয়তা ফোন লুকান লোকেশন অ্যাকাউন্ট মুছে",
        "answer_en": "Your privacy comes first: AponBazar never displays exact seller GPS coordinates publicly (only approximate area). You can hide your phone number per ad, log out all devices, or anonymize/delete your account from Dashboard → Settings.",
        "answer_bn": "আপনার গোপনীয়তা সুরক্ষিত: আপন বাজার কখনোই বিক্রেতার সঠিক GPS ঠিকানা প্রকাশ্যে দেখায় না (শুধু আনুমানিক এলাকা)। আপনি প্রতিটি বিজ্ঞাপনে ফোন নম্বর লুকাতে পারেন এবং সেটিংস থেকে সব ডিভাইস লগআউট বা অ্যাকাউন্ট মুছে ফেলতে পারেন।",
    },
    {
        "topic": "manage_ads",
        "keywords": "edit pause sold delete renew duplicate এডিট বিরতি বিক্রি ডিলিট কপি",
        "answer_en": "Go to Dashboard → My Ads to publish drafts, pause/resume active ads, mark items Reserved or Sold (sold ads leave default search automatically), duplicate listings, or delete them.",
        "answer_bn": "ড্যাশবোর্ড → 'আমার বিজ্ঞাপন'-এ গিয়ে খসড়া প্রকাশ, বিরতি/চালু, বুক বা বিক্রি হিসেবে চিহ্নিত (বিক্রি হওয়া বিজ্ঞাপন সার্চ থেকে স্বয়ংক্রিয়ভাবে সরে যায়), কপি বা ডিলিট করতে পারবেন।",
    },
    {
        "topic": "payments_escrow",
        "keywords": "payment bkash nagad card escrow refund subscription পেমেন্ট রিফান্ড এসক্রো সাবস্ক্রিপশন",
        "answer_en": "Normal classified listings support direct buyer-seller deals. Escrow/fund holding is currently disabled pending regulatory clearance. Any billing or refund disputes must be reviewed by our human support/finance team.",
        "answer_bn": "সাধারণ বিজ্ঞাপনে ক্রেতা ও বিক্রেতা সরাসরি কেনাবেচা করেন। নিয়ন্ত্রক অনুমোদন না পাওয়া পর্যন্ত এসক্রো/অর্থ আটকে রাখার সুবিধা বন্ধ আছে। কোনো বিলিং বা রিফান্ড বিরোধের জন্য হিউম্যান সাপোর্ট টিমে যোগাযোগ করুন।",
    },
]


def _retrieve_kb_snippets(message: str, limit: int = 2) -> list[dict[str, str]]:
    tokens = {t for t in re.findall(r"[\w\u0980-\u09FF]+", message.lower()) if len(t) >= 2}
    scored: list[tuple[int, dict[str, str]]] = []
    for item in SUPPORT_KB:
        kw_tokens = set(item["keywords"].lower().split())
        overlap = sum(1 for t in tokens if t in kw_tokens or any(t in k for k in kw_tokens))
        if overlap > 0:
            scored.append((overlap, item))
    scored.sort(key=lambda x: -x[0])
    return [x[1] for x in scored[:limit]]


async def support_chatbot_reply(
    db: AsyncSession, *, user_id: str | None, message: str, lang: str
) -> dict:
    snippets = _retrieve_kb_snippets(message)
    return await _run_with_guardrails(
        db,
        user_id=user_id,
        feature="support_chat",
        input_meta={"lang": lang, "kb_hits": len(snippets)},
        invoke=lambda p: p.support_reply(message=message, lang=lang, kb_snippets=snippets),
        fallback_invoke=lambda p: p.support_reply(message=message, lang=lang, kb_snippets=snippets),
    )


async def get_ai_usage_summary(db: AsyncSession) -> dict:
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    total_calls = (await db.scalar(select(func.count()).select_from(AIRequestLog))) or 0
    fallback_calls = (
        await db.scalar(
            select(func.count()).select_from(AIRequestLog).where(AIRequestLog.fallback_used.is_(True))
        )
    ) or 0
    total_cost = float(
        (await db.scalar(select(func.coalesce(func.sum(AIUsage.estimated_cost_usd), 0.0)))) or 0.0
    )
    today_cost = float(
        (
            await db.scalar(
                select(func.coalesce(func.sum(AIUsage.estimated_cost_usd), 0.0)).where(
                    AIUsage.created_at >= today_start
                )
            )
        )
        or 0.0
    )
    settings = get_settings()
    return {
        "total_calls": total_calls,
        "fallback_calls": fallback_calls,
        "total_estimated_cost_usd": round(total_cost, 6),
        "today_estimated_cost_usd": round(today_cost, 6),
        "daily_budget_usd": settings.ai_daily_budget_usd,
        "primary_provider": settings.ai_primary_provider,
    }
