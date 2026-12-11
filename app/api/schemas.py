"""Request/response models for the REST API."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserCreate(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$", max_length=320)
    password: str = Field(min_length=8, max_length=128)


class UserOut(_ORM):
    id: int
    email: str
    created_at: datetime


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class EmailOut(_ORM):
    id: int
    gmail_id: str
    sender_email: str
    sender_name: str | None
    subject: str
    received_at: datetime
    intent: str | None
    confidence: float | None
    status: str
    injection_flagged: bool
    error: str | None
    contact_id: int | None


class EmailDetail(EmailOut):
    body: str


class SyncResult(BaseModel):
    new_email_ids: list[int]


class ProcessOut(BaseModel):
    email_id: int
    status: str
    intent: str | None = None
    confidence: float | None = None
    injection_flags: list[str] = []
    actions: list[dict[str, Any]] = []
    draft_id: int | None = None
    notes: list[str] = []


class QueuedOut(BaseModel):
    queued_email_ids: list[int]


class ActionOut(_ORM):
    id: int
    tool_name: str
    arguments: dict[str, Any]
    result: dict[str, Any] | None
    success: bool
    created_at: datetime


class DraftOut(_ORM):
    id: int
    email_id: int
    to_address: str
    subject: str
    body: str
    status: str
    gmail_draft_id: str | None
    created_at: datetime
    reviewed_at: datetime | None


class DraftApprove(BaseModel):
    body: str | None = Field(default=None, min_length=1, max_length=4000,
                             description="Optional edited reply text.")


class InteractionOut(_ORM):
    id: int
    kind: str
    summary: str
    email_id: int | None
    created_at: datetime


class ContactOut(_ORM):
    id: int
    email: str
    name: str | None
    company: str | None
    status: str
    notes: str | None
    last_contacted_at: datetime | None
    created_at: datetime


class ContactDetail(ContactOut):
    interactions: list[InteractionOut]
