import json
import re
from abc import ABC, abstractmethod
from typing import Any

import httpx

BN_TO_EN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

EMAIL_RE = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
PHONE_RE = re.compile(r"(?:\+?88)?0?1[3-9]\d{8}")
NID_RE = re.compile(r"\b\d{10,17}\b")


def scrub_pii(text: str) -> str:
    """Strip emails, phone numbers, and NID-like numeric sequences before external LLM calls."""
    cleaned = EMAIL_RE.sub("[EMAIL]", text)
    cleaned = PHONE_RE.sub("[PHONE]", cleaned)
    cleaned = NID_RE.sub("[ID]", cleaned)
    return cleaned


def parse_nl_search_rules(query: str) -> dict[str, Any]:
    """Deterministic bilingual (bn + en) natural-language search parser."""
    normalized = query.translate(BN_TO_EN_DIGITS).strip()
    lower = normalized.lower()

    # Price extraction: "under 40,000", "below 40000", "৪০,০০০ টাকার নিচে", "40k"
    max_price: float | None = None
    min_price: float | None = None

    k_match = re.search(r"(?:under|below|max|less than|<=?)\s*(\d+(?:\.\d+)?)\s*k\b", lower)
    if k_match:
        max_price = float(k_match.group(1)) * 1000
    else:
        en_max = re.search(
            r"(?:under|below|max|less than|within|<=?)\s*(?:bdt|tk|taka|৳)?\s*([\d,]+)", lower
        )
        bn_max = re.search(r"([\d,]+)\s*(?:টাকার?|টাকা|tk|bdt)?\s*(?:নিচে|কম|মধ্যে|এর নিচে)", lower)
        if en_max:
            max_price = float(en_max.group(1).replace(",", ""))
        elif bn_max:
            max_price = float(bn_max.group(1).replace(",", ""))

    en_min = re.search(r"(?:above|over|min|more than|>=?)\s*(?:bdt|tk|taka|৳)?\s*([\d,]+)", lower)
    bn_min = re.search(r"([\d,]+)\s*(?:টাকার?|টাকা|tk|bdt)?\s*(?:উপরে|বেশি)", lower)
    if en_min:
        min_price = float(en_min.group(1).replace(",", ""))
    elif bn_min:
        min_price = float(bn_min.group(1).replace(",", ""))

    condition: str | None = None
    if any(w in lower for w in ("used", "second hand", "secondhand", "ব্যবহৃত", "পুরাতন")):
        condition = "used"
    elif any(w in lower for w in ("refurbished", "রিফার্বিশড")):
        condition = "refurbished"
    elif any(w in lower for w in ("brand new", "new ", "নতুন")):
        condition = "new"

    category_slug: str | None = None
    cat_keywords = [
        ("mobiles", ("iphone", "আইফোন", "phone", "mobile", "smartphone", "samsung", "xiaomi", "ফোন", "মোবাইল")),
        ("electronics", ("laptop", "macbook", "desktop", "camera", "tv", "television", "monitor", "ল্যাপটপ", "ক্যামেরা")),
        ("vehicles", ("car", "motorcycle", "bike", "truck", "scooter", "গাড়ি", "গাড়ি", "মোটরসাইকেল", "বাইক")),
        ("property", ("apartment", "flat", "house", "land", "room", "sublet", "office", "bedroom", "ফ্ল্যাট", "বাসা", "জমি")),
        ("jobs", ("job", "developer", "engineer", "remote", "intern", "vacancy", "চাকরি", "জব")),
        ("services", ("service", "repair", "tutor", "design", "plumbing", "সার্ভিস", "মেরামত")),
    ]
    for slug, kws in cat_keywords:
        if any(k in lower for k in kws):
            category_slug = slug
            break

    location_hint: str | None = None
    for loc_kw, label in [
        ("mirpur", "Mirpur"),
        ("মিরপুর", "Mirpur"),
        ("dhanmondi", "Dhanmondi"),
        ("ধানমন্ডি", "Dhanmondi"),
        ("uttara", "Uttara"),
        ("উত্তরা", "Uttara"),
        ("gulshan", "Gulshan"),
        ("গুলশান", "Gulshan"),
        ("dhaka", "Dhaka"),
        ("ঢাকা", "Dhaka"),
        ("chattogram", "Chattogram"),
        ("chittagong", "Chattogram"),
        ("চট্টগ্রাম", "Chattogram"),
        ("sylhet", "Sylhet"),
        ("সিলেট", "Sylhet"),
        ("rajshahi", "Rajshahi"),
        ("রাজশাহী", "Rajshahi"),
        ("khulna", "Khulna"),
        ("খুলনা", "Khulna"),
    ]:
        if loc_kw in lower:
            location_hint = label
            break

    # Extract meaningful search keywords (drop price & filler tokens)
    stop_words = {
        "find", "me", "a", "an", "the", "in", "under", "below", "above", "over", "near",
        "my", "location", "bdt", "tk", "taka", "for", "with", "less", "than", "more",
        "used", "new", "refurbished", "ব্যবহৃত", "নতুন", "টাকার", "টাকা", "নিচে", "উপরে",
        "মধ্যে", "এর", "কম", "বেশি", "একটি", "খুঁজছি", "চাই", "ঢাকায়", "ঢাকা", "মিরপুর",
        "mirpur", "dhanmondi", "uttara", "dhaka", "chattogram", "sylhet", "rajshahi", "khulna",
    }
    clean_tokens = [
        t for t in re.findall(r"[\w\u0980-\u09FF]+", lower)
        if t not in stop_words and not t.replace(",", "").isdigit()
    ]
    keywords = " ".join(clean_tokens[:6])

    return {
        "category_slug": category_slug,
        "condition": condition,
        "min_price_bdt": min_price,
        "max_price_bdt": max_price,
        "location_hint": location_hint,
        "keywords": keywords,
    }


class ProviderResult:
    def __init__(
        self,
        data: dict[str, Any],
        *,
        provider: str,
        model: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        estimated_cost_usd: float = 0.0,
    ) -> None:
        self.data = data
        self.provider = provider
        self.model = model
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.estimated_cost_usd = estimated_cost_usd


class AIProvider(ABC):
    name: str
    model: str

    @abstractmethod
    async def generate_ad_draft(
        self, *, hints: str, lang: str, category_names: list[str]
    ) -> ProviderResult: ...

    @abstractmethod
    async def parse_search_query(self, *, query: str, lang: str) -> ProviderResult: ...

    @abstractmethod
    async def support_reply(
        self, *, message: str, lang: str, kb_snippets: list[dict[str, str]]
    ) -> ProviderResult: ...


class DeterministicFallbackProvider(AIProvider):
    name = "fallback"
    model = "rules-v1"

    async def generate_ad_draft(
        self, *, hints: str, lang: str, category_names: list[str]
    ) -> ProviderResult:
        clean_hints = scrub_pii(hints).strip()
        parsed = parse_nl_search_rules(clean_hints)
        title_base = clean_hints[:80].strip() if clean_hints else (
            "পণ্য বিক্রির বিজ্ঞাপন" if lang == "bn" else "Product for Sale"
        )
        if lang == "bn":
            description = (
                f"{title_base}\n\n"
                "দয়া করে প্রকাশের আগে নিচের তথ্যগুলো নিজে যাচাই ও যুক্ত করুন:\n"
                "- পণ্যের সঠিক অবস্থা (নতুন / ব্যবহৃত / রিফার্বিশড)\n"
                "- সাথে থাকা অ্যাক্সেসরিজ ও ওয়ারেন্টি তথ্য\n"
                "- ব্যবহারের সময়কাল ও বিক্রির কারণ"
            )
            tips = [
                "প্রাকৃতিক আলোতে সামনের, পেছনের এবং পাশের পরিষ্কার ছবি তুলুন।",
                "পণ্যের সঠিক মডেল, মেমোরি/সাইজ এবং দাম উল্লেখ করুন।",
                "প্রকাশের আগে AI পরামর্শকৃত তথ্যগুলো নিজে যাচাই করুন।",
            ]
        else:
            description = (
                f"{title_base}\n\n"
                "Please verify and add the following details before publishing:\n"
                "- Exact product condition (New / Used / Refurbished)\n"
                "- Included accessories and warranty details\n"
                "- Usage duration and reason for selling"
            )
            tips = [
                "Upload clear photos of front, back, and sides in natural light.",
                "Specify exact model, key specifications, and asking price.",
                "Review and confirm all details before publishing.",
            ]

        brand_guess = None
        for brand in ("Apple", "Samsung", "Xiaomi", "OnePlus", "HP", "Dell", "Lenovo", "Toyota", "Honda", "Yamaha"):
            if brand.lower() in clean_hints.lower():
                brand_guess = brand
                break

        tags = [t for t in parsed["keywords"].split() if len(t) >= 2][:6]
        return ProviderResult(
            data={
                "suggested_title": title_base,
                "suggested_description": description,
                "suggested_category_slug": parsed["category_slug"],
                "suggested_brand": brand_guess,
                "suggested_tags": tags,
                "quality_tips": tips,
                "requires_user_review": True,
                "anti_fabrication_notice": (
                    "Draft excludes unverified claims about condition, warranty, ownership, or authenticity."
                ),
            },
            provider=self.name,
            model=self.model,
        )

    async def parse_search_query(self, *, query: str, lang: str) -> ProviderResult:
        return ProviderResult(
            data=parse_nl_search_rules(scrub_pii(query)),
            provider=self.name,
            model=self.model,
        )

    async def support_reply(
        self, *, message: str, lang: str, kb_snippets: list[dict[str, str]]
    ) -> ProviderResult:
        lower = message.lower()
        escalate_terms = (
            "refund", "scam", "fraud", "police", "ban", "banned", "suspended", "human",
            "agent", "dispute", "complaint", "রিফান্ড", "প্রতারণা", "স্ক্যাম", "ব্যান",
            "সাসপেন্ড", "মানুষ", "এজেন্ট", "অভিযোগ",
        )
        escalate = any(term in lower for term in escalate_terms)
        if kb_snippets:
            top = kb_snippets[0]
            answer = top["answer_bn"] if lang == "bn" else top["answer_en"]
            citations = [s["topic"] for s in kb_snippets[:2]]
        else:
            answer = (
                "আপনার প্রশ্নের জন্য ধন্যবাদ! বিজ্ঞাপন দেওয়া, নিরাপদ কেনাবেচা, সার্চ বা অ্যাকাউন্ট সেটিংস বিষয়ে আমাকে জিজ্ঞাসা করতে পারেন। সরাসরি সহায়তার জন্য রিপোর্ট বা সাপোর্ট টিকেট ব্যবহার করুন।"
                if lang == "bn"
                else "Thanks for reaching out! You can ask me about posting free ads, safe trading tips, searching, chat/offers, privacy, or account settings. For account-specific disputes or refunds, please contact human support."
            )
            citations = []
        if escalate:
            extra = (
                "\n\n⚠️ রিফান্ড, প্রতারণা বা অ্যাকাউন্ট সাসপেনশন বিষয়ে AI চূড়ান্ত সিদ্ধান্ত দেয় না — অনুগ্রহ করে রিপোর্ট বা সাপোর্ট টিকেটের মাধ্যমে হিউম্যান সাপোর্ট টিমের সাথে যোগাযোগ করুন।"
                if lang == "bn"
                else "\n\n⚠️ AI cannot approve refunds, bans, or dispute rulings — please escalate to our human support team or use the Report button."
            )
            answer += extra
        return ProviderResult(
            data={
                "reply": answer,
                "citations": citations,
                "escalate_to_human": escalate,
                "disclaimer": "AI support guidance — verify account-specific policies with human support.",
            },
            provider=self.name,
            model=self.model,
        )


class GeminiProvider(AIProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout: float = 8.0) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    async def _call_json(self, prompt: str) -> ProviderResult:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                url,
                params={"key": self.api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            text = payload["candidates"][0]["content"]["parts"][0]["text"]
            usage = payload.get("usageMetadata", {})
            pt = int(usage.get("promptTokenCount", 0))
            ct = int(usage.get("candidatesTokenCount", 0))
            # Flash-tier indicative cost (~$0.10/M input, $0.40/M output)
            cost = round((pt * 0.10 + ct * 0.40) / 1_000_000, 6)
            return ProviderResult(
                data=json.loads(text),
                provider=self.name,
                model=self.model,
                prompt_tokens=pt,
                completion_tokens=ct,
                estimated_cost_usd=cost,
            )

    async def generate_ad_draft(
        self, *, hints: str, lang: str, category_names: list[str]
    ) -> ProviderResult:
        safe_hints = scrub_pii(hints)
        prompt = (
            "Return JSON with keys: suggested_title, suggested_description, "
            "suggested_category_slug, suggested_brand, suggested_tags (array), "
            "quality_tips (array). Never fabricate condition, warranty, ownership, "
            f"or authenticity. Language={lang}. Categories={category_names}. Hints={safe_hints}"
        )
        res = await self._call_json(prompt)
        res.data["requires_user_review"] = True
        res.data["anti_fabrication_notice"] = (
            "Review all AI-generated fields carefully before publishing."
        )
        return res

    async def parse_search_query(self, *, query: str, lang: str) -> ProviderResult:
        safe_q = scrub_pii(query)
        prompt = (
            "Parse this Bangladesh marketplace search query into JSON keys: "
            "category_slug (mobiles|electronics|vehicles|property|jobs|services|null), "
            "condition (new|used|refurbished|null), min_price_bdt (number|null), "
            "max_price_bdt (number|null), location_hint (string|null), keywords (string). "
            f"Query={safe_q}"
        )
        return await self._call_json(prompt)

    async def support_reply(
        self, *, message: str, lang: str, kb_snippets: list[dict[str, str]]
    ) -> ProviderResult:
        safe_msg = scrub_pii(message)
        prompt = (
            "You are AponBazar's customer support assistant for Bangladesh. "
            "Never promise refunds, account bans, or legal outcomes. "
            "Return JSON keys: reply (string), citations (array of topic strings), "
            f"escalate_to_human (boolean). Language={lang}. FAQ={kb_snippets}. User={safe_msg}"
        )
        res = await self._call_json(prompt)
        res.data["disclaimer"] = "AI support guidance — verify account-specific policies with human support."
        return res


class OpenAIProvider(AIProvider):
    name = "openai"

    def __init__(self, api_key: str, model: str, timeout: float = 8.0) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    async def _call_json(self, prompt: str) -> ProviderResult:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "response_format": {"type": "json_object"},
                    "temperature": 0.2,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            text = payload["choices"][0]["message"]["content"]
            usage = payload.get("usage", {})
            pt = int(usage.get("prompt_tokens", 0))
            ct = int(usage.get("completion_tokens", 0))
            cost = round((pt * 0.15 + ct * 0.60) / 1_000_000, 6)
            return ProviderResult(
                data=json.loads(text),
                provider=self.name,
                model=self.model,
                prompt_tokens=pt,
                completion_tokens=ct,
                estimated_cost_usd=cost,
            )

    async def generate_ad_draft(
        self, *, hints: str, lang: str, category_names: list[str]
    ) -> ProviderResult:
        safe_hints = scrub_pii(hints)
        prompt = (
            "Return JSON with keys: suggested_title, suggested_description, "
            "suggested_category_slug, suggested_brand, suggested_tags (array), "
            "quality_tips (array). Never fabricate condition, warranty, ownership, "
            f"or authenticity. Language={lang}. Categories={category_names}. Hints={safe_hints}"
        )
        res = await self._call_json(prompt)
        res.data["requires_user_review"] = True
        res.data["anti_fabrication_notice"] = (
            "Review all AI-generated fields carefully before publishing."
        )
        return res

    async def parse_search_query(self, *, query: str, lang: str) -> ProviderResult:
        safe_q = scrub_pii(query)
        prompt = (
            "Parse this Bangladesh marketplace search query into JSON keys: "
            "category_slug, condition, min_price_bdt, max_price_bdt, location_hint, keywords. "
            f"Query={safe_q}"
        )
        return await self._call_json(prompt)

    async def support_reply(
        self, *, message: str, lang: str, kb_snippets: list[dict[str, str]]
    ) -> ProviderResult:
        safe_msg = scrub_pii(message)
        prompt = (
            "You are AponBazar's customer support assistant for Bangladesh. "
            "Never promise refunds, account bans, or legal outcomes. "
            "Return JSON keys: reply (string), citations (array), escalate_to_human (boolean). "
            f"Language={lang}. FAQ={kb_snippets}. User={safe_msg}"
        )
        res = await self._call_json(prompt)
        res.data["disclaimer"] = "AI support guidance — verify account-specific policies with human support."
        return res


def build_provider(name: str, *, gemini_key: str | None, gemini_model: str, openai_key: str | None, openai_model: str, timeout: float) -> AIProvider:
    if name == "gemini" and gemini_key:
        return GeminiProvider(gemini_key, gemini_model, timeout)
    if name == "openai" and openai_key:
        return OpenAIProvider(openai_key, openai_model, timeout)
    return DeterministicFallbackProvider()
