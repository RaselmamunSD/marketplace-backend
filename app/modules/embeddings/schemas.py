from pydantic import BaseModel, Field


class SemanticSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    category_id: str | None = None
    division_id: str | None = None
    district_id: str | None = None
    area_id: str | None = None
    condition: str | None = Field(default=None, pattern="^(new|used|refurbished|na)$")
    min_price: float | None = Field(default=None, ge=0)
    max_price: float | None = Field(default=None, ge=0)
    limit: int = Field(default=20, ge=1, le=50)
    mode: str = Field(default="hybrid", pattern="^(hybrid|semantic|keyword)$")


class ReindexRequest(BaseModel):
    category_id: str | None = None
    retry_failed_only: bool = False
