from pydantic import BaseModel, Field


class UserStatusUpdateRequest(BaseModel):
    status: str = Field(pattern="^(active|suspended|banned)$")
    note: str | None = Field(default=None, max_length=500)


class UserVerifyRequest(BaseModel):
    is_verified_seller: bool | None = None
    is_verified_business: bool | None = None
    note: str | None = Field(default=None, max_length=500)


class UserRolesUpdateRequest(BaseModel):
    roles: list[str] = Field(min_length=1)
    note: str | None = Field(default=None, max_length=500)


class ModerationListingDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(approve|reject|remove)$")
    reason_code: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=500)


class ReportResolveRequest(BaseModel):
    status: str = Field(pattern="^(resolved|dismissed)$")
    note: str | None = Field(default=None, max_length=500)


class SettingUpdateRequest(BaseModel):
    value: object
    description: str | None = Field(default=None, max_length=255)
