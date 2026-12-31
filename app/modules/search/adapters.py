from abc import ABC, abstractmethod
from difflib import SequenceMatcher
from typing import Any

import httpx

from app.modules.locations.service import haversine_km

# Bilingual Bangladesh marketplace synonym clusters (en + bn + transliteration)
SYNONYM_GROUPS: list[set[str]] = [
    {"phone", "mobile", "smartphone", "ফোন", "মোবাইল", "স্মার্টফোন"},
    {"iphone", "আইফোন"},
    {"car", "gari", "auto", "গাড়ি", "গাড়ি", "কার"},
    {"bike", "motorcycle", "motorbike", "বাইক", "মোটরসাইকেল"},
    {"flat", "apartment", "ফ্ল্যাট", "অ্যাপার্টমেন্ট", "বাসা"},
    {"laptop", "notebook", "ল্যাপটপ"},
    {"job", "chakri", "vacancy", "চাকরি", "জব"},
]


def expand_tokens(query: str) -> set[str]:
    tokens = {t.strip().lower() for t in query.split() if t.strip()}
    expanded = set(tokens)
    for tok in tokens:
        for group in SYNONYM_GROUPS:
            if tok in group:
                expanded.update(group)
    return expanded


def _token_score(token: str, doc_tokens: list[str]) -> float:
    if any(token in dt for dt in doc_tokens):
        return 1.0
    best = 0.0
    threshold = 0.80 if len(token) <= 5 else 0.75
    for dt in doc_tokens:
        if len(dt) < 3 or len(token) < 3:
            continue
        # Guard against prefix-stripped false positives (e.g., "iphone" vs "phone")
        if len(token) <= 6 and token[0] != dt[0]:
            continue
        ratio = SequenceMatcher(None, token, dt).ratio()
        if ratio >= threshold and ratio > best:
            best = ratio * 0.8
    return best


class SearchEngineAdapter(ABC):
    @abstractmethod
    async def upsert_document(self, doc: dict[str, Any]) -> None: ...

    @abstractmethod
    async def delete_document(self, doc_id: str) -> None: ...

    @abstractmethod
    async def search(self, params: dict[str, Any]) -> tuple[list[dict[str, Any]], int]: ...

    @abstractmethod
    async def autocomplete(self, query: str, limit: int = 8) -> list[str]: ...

    @abstractmethod
    def clear(self) -> None: ...


class LocalSearchAdapter(SearchEngineAdapter):
    """Deterministic in-memory search adapter supporting bn/en synonyms, typos & geo radius."""

    def __init__(self) -> None:
        self._docs: dict[str, dict[str, Any]] = {}

    async def upsert_document(self, doc: dict[str, Any]) -> None:
        self._docs[doc["id"]] = doc

    async def delete_document(self, doc_id: str) -> None:
        self._docs.pop(doc_id, None)

    def clear(self) -> None:
        self._docs.clear()

    async def search(self, params: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        q = (params.get("q") or "").strip()
        raw_tokens = [t.lower() for t in q.split() if t.strip()]
        synonym_groups = [expand_tokens(t) for t in raw_tokens]

        category_id = params.get("category_id")
        division_id = params.get("division_id")
        district_id = params.get("district_id")
        area_id = params.get("area_id")
        condition = params.get("condition")
        brand = (params.get("brand") or "").lower() or None
        min_price = params.get("min_price")
        max_price = params.get("max_price")
        delivery = params.get("delivery")
        lat = params.get("lat")
        lon = params.get("lon")
        radius_km = params.get("radius_km")
        attr_filters: dict[str, str] = params.get("attrs") or {}
        sort = params.get("sort") or "relevance"
        page = max(1, int(params.get("page") or 1))
        limit = min(50, max(1, int(params.get("limit") or 20)))

        scored: list[tuple[float, float | None, dict[str, Any]]] = []
        for doc in self._docs.values():
            if doc.get("status") not in ("active", "reserved"):
                continue
            if category_id and doc.get("category_id") != category_id:
                continue
            loc = doc.get("location") or {}
            if division_id and loc.get("division_id") != division_id:
                continue
            if district_id and loc.get("district_id") != district_id:
                continue
            if area_id and loc.get("area_id") != area_id:
                continue
            if condition and doc.get("condition") != condition:
                continue
            if brand and (doc.get("brand") or "").lower() != brand:
                continue
            price = doc.get("price_bdt")
            if min_price is not None and (price is None or price < min_price):
                continue
            if max_price is not None and (price is None or price > max_price):
                continue
            if delivery is not None and bool(doc.get("delivery_available")) != delivery:
                continue
            doc_attrs = {k: str(v).lower() for k, v in (doc.get("attributes") or {}).items()}
            if any(doc_attrs.get(k) != str(v).lower() for k, v in attr_filters.items()):
                continue

            distance_km: float | None = None
            if lat is not None and lon is not None and loc.get("lat") is not None:
                distance_km = haversine_km(lat, lon, loc["lat"], loc["lon"])
                if radius_km is not None and distance_km > radius_km:
                    continue

            score = 1.0
            if synonym_groups:
                haystack = " ".join(
                    [
                        doc.get("title", ""),
                        doc.get("description", ""),
                        doc.get("brand") or "",
                        doc.get("model") or "",
                        doc.get("category_name_en") or "",
                        doc.get("category_name_bn") or "",
                        loc.get("public_area_label") or "",
                    ]
                ).lower()
                doc_tokens = haystack.split()
                total_score = 0.0
                matched_all = True
                for group in synonym_groups:
                    best = max((_token_score(cand, doc_tokens) for cand in group), default=0.0)
                    if best <= 0.0:
                        matched_all = False
                        break
                    total_score += best
                if not matched_all:
                    continue
                score = total_score / len(synonym_groups)

            # Slight boost for sponsored (still clearly labeled in payload)
            out_doc = dict(doc)
            if distance_km is not None:
                out_doc["distance_km"] = round(distance_km, 2)
            scored.append((score, distance_km, out_doc))

        if sort == "price_asc":
            scored.sort(key=lambda x: (x[2].get("price_bdt") is None, x[2].get("price_bdt") or 0))
        elif sort == "price_desc":
            scored.sort(key=lambda x: -(x[2].get("price_bdt") or 0))
        elif sort == "newest":
            scored.sort(key=lambda x: x[2].get("published_at") or "", reverse=True)
        elif sort == "oldest":
            scored.sort(key=lambda x: x[2].get("published_at") or "")
        elif sort == "views":
            scored.sort(key=lambda x: -(x[2].get("views_count") or 0))
        elif sort == "nearest" and lat is not None and lon is not None:
            scored.sort(key=lambda x: x[1] if x[1] is not None else 1e9)
        else:
            scored.sort(
                key=lambda x: (
                    1 if x[2].get("is_sponsored") else 0,
                    x[0],
                    x[2].get("published_at") or "",
                ),
                reverse=True,
            )

        total = len(scored)
        start = (page - 1) * limit
        page_items = [item[2] for item in scored[start : start + limit]]
        return page_items, total

    async def autocomplete(self, query: str, limit: int = 8) -> list[str]:
        q = query.strip().lower()
        if not q:
            return []
        suggestions: list[str] = []
        seen: set[str] = set()
        for doc in self._docs.values():
            if doc.get("status") != "active":
                continue
            title = doc.get("title", "")
            if q in title.lower() and title.lower() not in seen:
                seen.add(title.lower())
                suggestions.append(title)
            if len(suggestions) >= limit:
                break
        return suggestions


class MeilisearchAdapter(SearchEngineAdapter):
    """HTTP adapter for Meilisearch (used when SEARCH_ENGINE=meilisearch)."""

    def __init__(self, base_url: str, api_key: str | None, index_name: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.index_name = index_name

    async def upsert_document(self, doc: dict[str, Any]) -> None:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(
                f"{self.base_url}/indexes/{self.index_name}/documents",
                headers=self.headers,
                json=[doc],
            )

    async def delete_document(self, doc_id: str) -> None:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.delete(
                f"{self.base_url}/indexes/{self.index_name}/documents/{doc_id}",
                headers=self.headers,
            )

    async def search(self, params: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        filters = ['status IN ["active", "reserved"]']
        if params.get("category_id"):
            filters.append(f'category_id = "{params["category_id"]}"')
        if params.get("condition"):
            filters.append(f'condition = "{params["condition"]}"')
        if params.get("min_price") is not None:
            filters.append(f'price_bdt >= {params["min_price"]}')
        if params.get("max_price") is not None:
            filters.append(f'price_bdt <= {params["max_price"]}')
        body = {
            "q": params.get("q") or "",
            "filter": " AND ".join(filters),
            "limit": min(50, max(1, int(params.get("limit") or 20))),
            "offset": (max(1, int(params.get("page") or 1)) - 1) * int(params.get("limit") or 20),
        }
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{self.base_url}/indexes/{self.index_name}/search",
                headers=self.headers,
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
            return data.get("hits", []), int(data.get("estimatedTotalHits", 0))

    async def autocomplete(self, query: str, limit: int = 8) -> list[str]:
        hits, _ = await self.search({"q": query, "limit": limit})
        return [h.get("title", "") for h in hits if h.get("title")]

    def clear(self) -> None:
        return None
