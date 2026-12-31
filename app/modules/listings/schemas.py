from pydantic import BaseModel, Field, field_validator, model_validator

from app.modules.auth.schemas import normalize_bd_phone


class ListingCreateRequest(BaseModel):
    category_id: str = Field(min_length=1, max_length=36)
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=10, max_length=10000)
    price_bdt: float | None = Field(default=None, ge=0)
    price_type: str = Field(default="negotiable", pattern="^(fixed|negotiable|contact)$")
    condition: str = Field(default="used", pattern="^(new|used|refurbished|na)$")
    brand: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=80)
    delivery_available: bool = False
    show_phone: bool = True
    contact_phone: str | None = None
    preferred_contact: str = Field(default="both", pattern="^(chat|phone|both)$")
    area_id: str = Field(min_length=1, max_length=36)
    exact_lat: float | None = Field(default=None, ge=-90, le=90)
    exact_lon: float | None = Field(default=None, ge=-180, le=180)
    attributes: dict = Field(default_factory=dict)
    media_ids: list[str] = Field(default_factory=list)
    submit_for_review: bool = False

    @field_validator("contact_phone")
    @classmethod
    def validate_phone(cls, v: str | None) -> str | None:
        return normalize_bd_phone(v) if v else None

    @model_validator(mode="after")
    def validate_price(self) -> "ListingCreateRequest":
        if self.price_type != "contact" and self.price_bdt is None:
            raise ValueError("price_bdt is required unless price_type is 'contact'.")
        return self


class ListingUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=160)
    description: str | None = Field(default=None, min_length=10, max_length=10000)
    price_bdt: float | None = Field(default=None, ge=0)
    price_type: str | None = Field(default=None, pattern="^(fixed|negotiable|contact)$")
    condition: str | None = Field(default=None, pattern="^(new|used|refurbished|na)$")
    brand: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=80)
    delivery_available: bool | None = None
    show_phone: bool | None = None
    preferred_contact: str | None = Field(default=None, pattern="^(chat|phone|both)$")
    attributes: dict | None = None
    media_ids: list[str] | None = None


class ModerationDecisionRequest(BaseModel):
    reason_code: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=500)


class ReportListingRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=80)
    details: str | None = Field(default=None, max_length=1000)
