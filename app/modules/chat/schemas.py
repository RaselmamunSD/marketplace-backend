from pydantic import BaseModel, Field


class ConversationCreateRequest(BaseModel):
    listing_id: str = Field(min_length=1, max_length=36)


class MessageCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=2000)
    message_type: str = Field(default="text", pattern="^(text|image)$")
    client_msg_id: str | None = Field(default=None, max_length=64)
    reply_to_id: str | None = Field(default=None, max_length=36)


class OfferCreateRequest(BaseModel):
    amount_bdt: float = Field(gt=0)
    note: str | None = Field(default=None, max_length=300)


class OfferRespondRequest(BaseModel):
    action: str = Field(pattern="^(accept|reject|counter|withdraw)$")
    counter_amount_bdt: float | None = Field(default=None, gt=0)
    note: str | None = Field(default=None, max_length=300)


class ChatReportRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=80)
    details: str | None = Field(default=None, max_length=1000)
