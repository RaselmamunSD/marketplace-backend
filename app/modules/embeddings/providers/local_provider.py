import hashlib
import io
import math
import re

from PIL import Image

from app.modules.embeddings.interfaces import EmbeddingProvider, ImageEmbeddingProvider

# Canonical cross-lingual concept mapping (Bengali <-> English <-> transliteration)
# so local fallback / offline CI embeddings retrieve semantically across both languages!
CONCEPT_CANON: dict[str, str] = {
    "ফোন": "phone", "মোবাইল": "phone", "স্মার্টফোন": "phone", "mobile": "phone", "smartphone": "phone",
    "আইফোন": "iphone", "iphone": "iphone",
    "স্যামসাং": "samsung", "samsung": "samsung",
    "ক্যামেরা": "camera", "camera": "camera",
    "ল্যাপটপ": "laptop", "laptop": "laptop", "notebook": "laptop", "gaming": "gaming", "গেমিং": "gaming",
    "গাড়ি": "car", "গাড়ি": "car", "কার": "car", "gari": "car", "car": "car",
    "মোটরসাইকেল": "motorcycle", "বাইক": "motorcycle", "bike": "motorcycle", "motorbike": "motorcycle",
    "ফ্ল্যাট": "apartment", "অ্যাপার্টমেন্ট": "apartment", "বাসা": "apartment", "flat": "apartment",
    "ভাড়া": "rent", "rent": "rent",
    "বেডরুম": "bedroom", "bedroom": "bedroom",
    "চাকরি": "job", "জব": "job", "job": "job", "developer": "developer", "remote": "remote",
    "ব্যবহৃত": "used", "পুরাতন": "used", "used": "used",
    "নতুন": "new", "new": "new",
    "ঢাকা": "dhaka", "ঢাকায়": "dhaka", "dhaka": "dhaka",
    "মিরপুর": "mirpur", "mirpur": "mirpur",
    "ধানমন্ডি": "dhanmondi", "dhanmondi": "dhanmondi",
    "ভালো": "good", "good": "good", "কম": "cheap", "budget": "cheap", "cheap": "cheap",
}

TOKEN_RE = re.compile(r"[\w\u0980-\u09FF]+")


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


def _add_feature(vec: list[float], token: str, weight: float, dim: int) -> None:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    idx = int.from_bytes(digest[:4], "little") % dim
    sign = 1.0 if (digest[4] & 1) == 0 else -1.0
    vec[idx] += sign * weight


class LocalMultilingualEmbeddingProvider(EmbeddingProvider):
    """Zero-cost deterministic multilingual embedding provider (bn + en + char n-grams).

    Ideal for offline development, CI testing, and graceful fallback when external
    embedding APIs are unconfigured or over budget. Never silently truncates dimensions.
    """

    name = "local"

    def __init__(
        self,
        *,
        model: str = "local-bn-en-hash-v1",
        model_version: str = "v1",
        dimension: int = 1536,
    ) -> None:
        self.model = model
        self.model_version = model_version
        self.dimension = dimension

    def _encode_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimension
        tokens = TOKEN_RE.findall(text.lower())
        for tok in tokens:
            canon = CONCEPT_CANON.get(tok, tok)
            _add_feature(vec, f"w:{canon}", 2.0, self.dimension)
            if len(canon) >= 3:
                for i in range(len(canon) - 2):
                    _add_feature(vec, f"g:{canon[i:i+3]}", 0.35, self.dimension)
        return _l2_normalize(vec)

    async def embed_text(self, text: str) -> list[float]:
        return self._encode_one(text)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._encode_one(t) for t in texts]


class LocalImageEmbeddingProvider(ImageEmbeddingProvider):
    """Separate image visual-descriptor vector space (512d) for similarity & dup detection.

    Combines downsampled spatial RGB luminance grids + color histograms into a
    normalized 512-dim vector. Kept strictly separate from text embedding spaces.
    """

    name = "local_vision"

    def __init__(
        self,
        *,
        model: str = "local-rgb-grid-v1",
        model_version: str = "v1",
        dimension: int = 512,
    ) -> None:
        self.model = model
        self.model_version = model_version
        self.dimension = dimension

    async def embed_image(self, image_bytes: bytes) -> list[float]:
        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB")
            # 12x12x3 spatial color grid = 432 dims
            small = rgb.resize((12, 12), Image.Resampling.LANCZOS)
            data = list(small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata())
            features: list[float] = []
            for r, g, b in data:
                features.extend([r / 255.0, g / 255.0, b / 255.0])
            # 16-bin RGB histogram = 48 dims (480 total)
            hist = rgb.histogram()
            for ch in range(3):
                slice_ch = hist[ch * 256 : (ch + 1) * 256]
                total = float(sum(slice_ch)) or 1.0
                for b_idx in range(16):
                    features.append(sum(slice_ch[b_idx * 16 : (b_idx + 1) * 16]) / total)
            # Pad to exact target dimension (never truncate silently)
            if len(features) > self.dimension:
                raise ValueError(
                    f"Image descriptor length {len(features)} exceeds configured dim {self.dimension}."
                )
            features.extend([0.0] * (self.dimension - len(features)))
            return _l2_normalize(features)
