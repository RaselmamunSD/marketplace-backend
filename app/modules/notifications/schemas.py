from typing import Any, Literal

from pydantic import BaseModel, Field


class DeviceTokenRegisterRequest(BaseModel):
    fcm_token: str = Field(..., min_length=10, max_length=500)
    platform: Literal["web", "android", "ios"] = "web"
    device_name: str | None = Field(default=None, max_length=120)


class NotificationPrefsUpdate(BaseModel):
    in_app: bool | None = None
    push: bool | None = None
    email: bool | None = None
    sms: bool | None = None
    price_drop_alerts: bool | None = None
    chat_alerts: bool | None = None


class AdminSendNotificationRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64)
    event_type: str = Field(default="system", max_length=50)
    title: str = Field(..., min_length=1, max_length=160)
    body: str = Field(..., min_length=1, max_length=1000)
    link_url: str | None = Field(default=None, max_length=500)
    data: dict[str, Any] = Field(default_factory=dict)
    send_push: bool = True


class SelfTestNotificationRequest(BaseModel):
    title: str = Field(default="AponBazar Test Notification", max_length=160)
    body: str = Field(
        default="আপনার নোটিফিকেশন ও Firebase Cloud Messaging সেটআপ সঠিকভাবে কাজ করছে!",
        max_length=500,
    )
    link_url: str | None = Field(default="/notifications", max_length=500)
