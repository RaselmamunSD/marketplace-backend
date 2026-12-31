from pydantic import BaseModel, Field


class AdGeneratorRequest(BaseModel):
    hints: str = Field(min_length=2, max_length=1500)
    lang: str = Field(default="bn", pattern="^(bn|en)$")
    media_ids: list[str] = Field(default_factory=list)


class ImageAnalysisRequest(BaseModel):
    media_id: str = Field(min_length=1, max_length=36)


class PriceSuggestionRequest(BaseModel):
    category_id: str = Field(min_length=1, max_length=36)
    brand: str | None = None
    condition: str | None = Field(default=None, pattern="^(new|used|refurbished|na)$")
    district_id: str | None = None


class SearchAssistantRequest(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    lang: str = Field(default="bn", pattern="^(bn|en)$")
    execute: bool = False


class SupportChatRequest(BaseModel):
    message: str = Field(min_length=2, max_length=1000)
    lang: str = Field(default="bn", pattern="^(bn|en)$")
