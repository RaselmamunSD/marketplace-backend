from pydantic import BaseModel, Field


class StoreCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    business_type: str = Field(
        default="general",
        pattern="^(general|car_dealer|property_agency|electronics_shop|recruiter|service_provider)$",
    )
    description: str | None = Field(default=None, max_length=2000)
    logo_url: str | None = Field(default=None, max_length=500)
    cover_url: str | None = Field(default=None, max_length=500)
    address: str | None = Field(default=None, max_length=300)
    contact_phone: str | None = Field(default=None, max_length=30)
    contact_email: str | None = Field(default=None, max_length=160)
    website_url: str | None = Field(default=None, max_length=300)
    social_links: dict[str, str] = Field(default_factory=dict)
    opening_hours: dict[str, str] = Field(default_factory=dict)


class StoreUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    business_type: str | None = Field(
        default=None,
        pattern="^(general|car_dealer|property_agency|electronics_shop|recruiter|service_provider)$",
    )
    description: str | None = Field(default=None, max_length=2000)
    logo_url: str | None = Field(default=None, max_length=500)
    cover_url: str | None = Field(default=None, max_length=500)
    address: str | None = Field(default=None, max_length=300)
    contact_phone: str | None = Field(default=None, max_length=30)
    contact_email: str | None = Field(default=None, max_length=160)
    website_url: str | None = Field(default=None, max_length=300)
    social_links: dict[str, str] | None = None
    opening_hours: dict[str, str] | None = None


class StoreBranchCreate(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    address: str = Field(min_length=4, max_length=300)
    area_label: str | None = Field(default=None, max_length=160)
    phone: str | None = Field(default=None, max_length=30)
    opening_hours: dict[str, str] = Field(default_factory=dict)
    is_primary: bool = False


class StoreMemberAdd(BaseModel):
    user_id: str = Field(min_length=1, max_length=36)
    role: str = Field(default="sales_agent", pattern="^(manager|sales_agent|inventory_editor)$")


class StoreReviewCreate(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


class StoreReviewReply(BaseModel):
    owner_reply: str = Field(min_length=1, max_length=1000)


class StoreLeadCreate(BaseModel):
    listing_id: str | None = None
    name: str = Field(min_length=2, max_length=120)
    phone: str = Field(min_length=6, max_length=30)
    message: str = Field(min_length=2, max_length=1500)
    source: str = Field(default="storefront", pattern="^(storefront|listing|chat|phone)$")


class StoreLeadUpdate(BaseModel):
    status: str | None = Field(default=None, pattern="^(new|contacted|converted|closed)$")
    assigned_to_id: str | None = None


class StoreVerificationDecision(BaseModel):
    status: str = Field(pattern="^(verified|rejected|pending)$")
    note: str | None = Field(default=None, max_length=500)
