"""CRM + agent tables.

Enums are stored as plain strings (not native DB enums) so adding a new value
never needs an ALTER TYPE migration, and tests can run on SQLite.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow


class Intent(StrEnum):
    MEETING_REQUEST = "meeting_request"
    SALES_LEAD = "sales_lead"
    SUPPORT_ISSUE = "support_issue"
    FOLLOW_UP = "follow_up"
    NEWSLETTER_SPAM = "newsletter_spam"
    OTHER = "other"


class EmailStatus(StrEnum):
    NEW = "new"
    PROCESSING = "processing"
    AWAITING_REVIEW = "awaiting_review"  # draft created, waiting for a human
    DONE = "done"
    IGNORED = "ignored"  # spam / newsletters
    NEEDS_HUMAN = "needs_human"  # low confidence or flagged as suspicious
    FAILED = "failed"


class ContactStatus(StrEnum):
    LEAD = "lead"
    CUSTOMER = "customer"
    PARTNER = "partner"
    OTHER = "other"


class DraftStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class InteractionKind(StrEnum):
    EMAIL_RECEIVED = "email_received"
    MEETING_SCHEDULED = "meeting_scheduled"
    REPLY_DRAFTED = "reply_drafted"
    REPLY_APPROVED = "reply_approved"
    NOTE = "note"


class User(Base, TimestampMixin):
    """A person who can log in to the API and approve drafts."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Contact(Base, TimestampMixin):
    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    company: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default=ContactStatus.OTHER)
    notes: Mapped[str | None] = mapped_column(Text)
    last_contacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    emails: Mapped[list["Email"]] = relationship(back_populates="contact")
    interactions: Mapped[list["Interaction"]] = relationship(
        back_populates="contact", order_by="Interaction.created_at"
    )


class Email(Base, TimestampMixin):
    __tablename__ = "emails"

    id: Mapped[int] = mapped_column(primary_key=True)
    gmail_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    thread_id: Mapped[str | None] = mapped_column(String(100))
    sender_email: Mapped[str] = mapped_column(String(320), index=True)
    sender_name: Mapped[str | None] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(500), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    intent: Mapped[str | None] = mapped_column(String(30))
    confidence: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default=EmailStatus.NEW, index=True)
    injection_flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)

    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"))
    contact: Mapped[Contact | None] = relationship(back_populates="emails")
    drafts: Mapped[list["Draft"]] = relationship(back_populates="email")
    actions: Mapped[list["AgentAction"]] = relationship(back_populates="email")


class Interaction(Base, TimestampMixin):
    """CRM timeline entry for a contact."""

    __tablename__ = "interactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"))
    email_id: Mapped[int | None] = mapped_column(ForeignKey("emails.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(30))
    summary: Mapped[str] = mapped_column(Text)

    contact: Mapped[Contact] = relationship(back_populates="interactions")


class Draft(Base, TimestampMixin):
    """A reply written by the agent. It is only ever saved as a Gmail *draft* after approval."""

    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email_id: Mapped[int] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"))
    to_address: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default=DraftStatus.PENDING, index=True)
    gmail_draft_id: Mapped[str | None] = mapped_column(String(100))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    email: Mapped[Email] = relationship(back_populates="drafts")


class CalendarEvent(Base, TimestampMixin):
    __tablename__ = "calendar_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    email_id: Mapped[int | None] = mapped_column(ForeignKey("emails.id", ondelete="SET NULL"))
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"))
    google_event_id: Mapped[str | None] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(300))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attendees: Mapped[list[str]] = mapped_column(JSON, default=list)


class AgentAction(Base, TimestampMixin):
    """Audit log: every tool the agent called, with its arguments and result."""

    __tablename__ = "agent_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    email_id: Mapped[int | None] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"))
    tool_name: Mapped[str] = mapped_column(String(50))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    success: Mapped[bool] = mapped_column(Boolean, default=True)

    email: Mapped[Email | None] = relationship(back_populates="actions")
