from pydantic import BaseModel, Field


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    bio: str | None = Field(default=None, max_length=500)
    avatar_url: str | None = Field(default=None, max_length=500)
    preferred_lang: str | None = Field(default=None, pattern="^(bn|en)$")
    default_area_id: str | None = Field(default=None, max_length=36)


class PreferencesUpdateRequest(BaseModel):
    notification_prefs: dict | None = None
    privacy_settings: dict | None = None


class ConsentItem(BaseModel):
    consent_type: str = Field(min_length=2, max_length=50)
    granted: bool
    policy_version: str = Field(default="1.0", max_length=20)


class ConsentsUpdateRequest(BaseModel):
    consents: list[ConsentItem]
