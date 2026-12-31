from pydantic import BaseModel, Field


class PromotionPlanCreate(BaseModel):
    code: str = Field(min_length=2, max_length=40)
    name_en: str = Field(min_length=2, max_length=120)
    name_bn: str = Field(min_length=2, max_length=120)
    promo_type: str = Field(pattern="^(featured|top|boost|sponsored|vip|urgent|highlighted)$")
    placement: str = Field(default="search", pattern="^(homepage|category|search|similar)$")
    price_bdt: float = Field(gt=0, le=500_000)
    duration_days: int = Field(ge=1, le=365)
    priority_rank: int = Field(default=10, ge=1, le=100)


class CouponCreate(BaseModel):
    code: str = Field(min_length=3, max_length=40)
    discount_type: str = Field(default="percent", pattern="^(percent|fixed)$")
    discount_value: float = Field(gt=0, le=100_000)
    min_order_bdt: float = Field(default=0, ge=0)
    max_uses: int = Field(default=100, ge=1, le=1_000_000)
    expires_at: str | None = None


class CreatePromotionOrderRequest(BaseModel):
    listing_id: str = Field(min_length=1, max_length=36)
    plan_code: str = Field(min_length=2, max_length=40)
    coupon_code: str | None = Field(default=None, max_length=40)
    auto_renew: bool = False
