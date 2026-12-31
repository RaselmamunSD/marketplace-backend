from pydantic import BaseModel, Field


class CategoryCreateRequest(BaseModel):
    parent_id: str | None = None
    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9-]+$")
    name_en: str = Field(min_length=2, max_length=120)
    name_bn: str = Field(min_length=1, max_length=120)
    icon: str | None = None
    sort_order: int = 0
    free_ad_limit: int = Field(default=5, ge=0, le=500)
    default_expiry_days: int = Field(default=30, ge=1, le=365)
    min_images: int = Field(default=0, ge=0, le=20)
    max_images: int = Field(default=10, ge=1, le=30)
    allowed_conditions: list[str] = Field(default_factory=lambda: ["new", "used", "refurbished"])
    requires_approval: bool = False
    is_active: bool = True
    is_regulated: bool = False


class CategoryUpdateRequest(BaseModel):
    name_en: str | None = Field(default=None, min_length=2, max_length=120)
    name_bn: str | None = Field(default=None, min_length=1, max_length=120)
    icon: str | None = None
    sort_order: int | None = None
    free_ad_limit: int | None = Field(default=None, ge=0, le=500)
    default_expiry_days: int | None = Field(default=None, ge=1, le=365)
    requires_approval: bool | None = None
    is_active: bool | None = None


class AttributeOptionInput(BaseModel):
    value: str = Field(min_length=1, max_length=100)
    label_en: str = Field(min_length=1, max_length=120)
    label_bn: str = Field(min_length=1, max_length=120)
    sort_order: int = 0


class CategoryAttributeCreateRequest(BaseModel):
    code: str = Field(min_length=2, max_length=60, pattern=r"^[a-z0-9_]+$")
    label_en: str = Field(min_length=2, max_length=120)
    label_bn: str = Field(min_length=1, max_length=120)
    field_type: str = Field(pattern="^(text|number|select|multiselect|boolean|date)$")
    is_required: bool = False
    is_filterable: bool = True
    sort_order: int = 0
    validation_rules: dict = Field(default_factory=dict)
    options: list[AttributeOptionInput] = Field(default_factory=list)
