import re

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

BD_PHONE_RE = re.compile(r"^\+8801[3-9]\d{8}$")


def normalize_bd_phone(phone: str) -> str:
    raw = phone.strip().replace(" ", "").replace("-", "")
    if raw.startswith("01") and len(raw) == 11:
        raw = "+88" + raw
    elif raw.startswith("8801") and len(raw) == 13:
        raw = "+" + raw
    if not BD_PHONE_RE.match(raw):
        raise ValueError("Phone must be a valid Bangladesh mobile number (+8801XXXXXXXXX).")
    return raw


class RegisterRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr | None = None
    phone: str | None = None
    password: str = Field(min_length=8, max_length=128)
    preferred_lang: str = Field(default="bn", pattern="^(bn|en)$")
    otp_code: str | None = Field(default=None, min_length=6, max_length=6, pattern=r"^\d{6}$")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str | None) -> str | None:
        return normalize_bd_phone(v) if v else None

    @model_validator(mode="after")
    def require_identifier(self) -> "RegisterRequest":
        if not self.email and not self.phone:
            raise ValueError("Either email or phone is required.")
        return self


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=255)  # email or BD phone
    password: str = Field(min_length=1, max_length=128)
    totp_code: str | None = None
    device_name: str | None = None
    platform: str = Field(default="web", max_length=30)


class OtpSendRequest(BaseModel):
    phone: str
    purpose: str = Field(default="login", pattern="^(login|verify_phone|password_reset)$")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_bd_phone(v)


class OtpVerifyRequest(BaseModel):
    phone: str
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    purpose: str = Field(default="login", pattern="^(login|verify_phone|password_reset)$")
    full_name: str | None = Field(default=None, max_length=120)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_bd_phone(v)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=20)


class FirebaseLoginRequest(BaseModel):
    id_token: str = Field(min_length=20, max_length=4096)
    preferred_lang: str = Field(default="bn", pattern="^(bn|en)$")
    device_name: str | None = None
    platform: str = Field(default="web", max_length=30)


class PhoneVerifyRequest(BaseModel):
    phone: str
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_bd_phone(v)


class TwoFactorCodeRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class PasswordForgotRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=255)


class PasswordResetRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=255)
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    new_password: str = Field(min_length=8, max_length=128)


class TokenPairResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    session_id: str
    user: dict


class SessionOut(BaseModel):
    id: str
    ip_address: str | None
    user_agent: str | None
    created_at: str
    expires_at: str
    revoked_at: str | None
