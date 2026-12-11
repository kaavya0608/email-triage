"""Data-access functions for the CRM.

Functions here call `flush()` (so new rows get IDs) but never `commit()`:
the caller (an API route or the agent) decides when a unit of work is done.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.db.models import (
    AgentAction,
    CalendarEvent,
    Contact,
    Draft,
    DraftStatus,
    Email,
    EmailStatus,
    Interaction,
    User,
)


class InvalidStateError(Exception):
    """Raised when an operation is not allowed in the object's current state."""


def normalize_email(address: str) -> str:
    return address.strip().lower()


# ---------- Users ----------


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    return await session.scalar(select(User).where(User.email == normalize_email(email)))


async def create_user(session: AsyncSession, email: str, hashed_password: str) -> User:
    user = User(email=normalize_email(email), hashed_password=hashed_password)
    session.add(user)
    await session.flush()
    return user


# ---------- Contacts ----------


async def get_contact_by_email(session: AsyncSession, email: str) -> Contact | None:
    return await session.scalar(select(Contact).where(Contact.email == normalize_email(email)))


async def get_contact(session: AsyncSession, contact_id: int) -> Contact | None:
    return await session.get(Contact, contact_id)


async def list_contacts(session: AsyncSession, limit: int = 100, offset: int = 0) -> list[Contact]:
    result = await session.scalars(
        select(Contact).order_by(Contact.updated_at.desc()).limit(limit).offset(offset)
    )
    return list(result)


async def upsert_contact(
    session: AsyncSession,
    email: str,
    *,
    name: str | None = None,
    company: str | None = None,
    status: str | None = None,
    notes: str | None = None,
) -> tuple[Contact, bool]:
    """Create the contact, or fill in fields on an existing one.

    Only non-empty values overwrite existing data, so a vague email never wipes
    out a company name we already know. Returns (contact, created).
    """
    contact = await get_contact_by_email(session, email)
    created = contact is None
    if contact is None:
        contact = Contact(email=normalize_email(email))
        session.add(contact)

    for field, value in {"name": name, "company": company, "status": status}.items():
        if value:
            setattr(contact, field, value)
    if notes:
        contact.notes = f"{contact.notes}\n{notes}" if contact.notes else notes

    contact.last_contacted_at = utcnow()
    await session.flush()
    return contact, created


# ---------- Emails ----------


async def get_email(session: AsyncSession, email_id: int) -> Email | None:
    return await session.get(Email, email_id)


async def get_email_by_gmail_id(session: AsyncSession, gmail_id: str) -> Email | None:
    return await session.scalar(select(Email).where(Email.gmail_id == gmail_id))


async def save_email(
    session: AsyncSession,
    *,
    gmail_id: str,
    sender_email: str,
    subject: str,
    body: str,
    received_at: datetime,
    sender_name: str | None = None,
    thread_id: str | None = None,
) -> tuple[Email, bool]:
    """Store an incoming email once. Re-syncing the same Gmail message is a no-op."""
    existing = await get_email_by_gmail_id(session, gmail_id)
    if existing is not None:
        return existing, False

    email = Email(
        gmail_id=gmail_id,
        thread_id=thread_id,
        sender_email=normalize_email(sender_email),
        sender_name=sender_name,
        subject=subject,
        body=body,
        received_at=received_at,
        status=EmailStatus.NEW,
    )
    session.add(email)
    await session.flush()
    return email, True


async def list_emails(
    session: AsyncSession, status: str | None = None, limit: int = 100
) -> list[Email]:
    query = select(Email).order_by(Email.received_at.desc()).limit(limit)
    if status:
        query = query.where(Email.status == status)
    return list(await session.scalars(query))


async def update_email(session: AsyncSession, email: Email, **fields: Any) -> Email:
    """Set processing results, e.g. intent=..., confidence=..., status=..., contact_id=..."""
    allowed = {"intent", "confidence", "status", "injection_flagged", "error", "contact_id"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"Cannot update email fields: {sorted(unknown)}")
    for key, value in fields.items():
        setattr(email, key, value)
    await session.flush()
    return email


# ---------- Interactions ----------


async def log_interaction(
    session: AsyncSession,
    contact_id: int,
    kind: str,
    summary: str,
    email_id: int | None = None,
) -> Interaction:
    interaction = Interaction(contact_id=contact_id, kind=kind, summary=summary, email_id=email_id)
    session.add(interaction)
    await session.flush()
    return interaction


async def list_interactions(session: AsyncSession, contact_id: int) -> list[Interaction]:
    result = await session.scalars(
        select(Interaction)
        .where(Interaction.contact_id == contact_id)
        .order_by(Interaction.created_at)
    )
    return list(result)


# ---------- Drafts ----------


async def create_draft(
    session: AsyncSession, email_id: int, to_address: str, subject: str, body: str
) -> Draft:
    draft = Draft(
        email_id=email_id,
        to_address=normalize_email(to_address),
        subject=subject,
        body=body,
        status=DraftStatus.PENDING,
    )
    session.add(draft)
    await session.flush()
    return draft


async def get_draft(session: AsyncSession, draft_id: int) -> Draft | None:
    return await session.get(Draft, draft_id)


async def list_drafts(
    session: AsyncSession, status: str | None = None, limit: int = 100
) -> list[Draft]:
    query = select(Draft).order_by(Draft.created_at.desc()).limit(limit)
    if status:
        query = query.where(Draft.status == status)
    return list(await session.scalars(query))


async def review_draft(
    session: AsyncSession,
    draft: Draft,
    *,
    approved: bool,
    reviewer_id: int | None,
    edited_body: str | None = None,
) -> Draft:
    """Approve or reject a pending draft. A draft can only be reviewed once."""
    if draft.status != DraftStatus.PENDING:
        raise InvalidStateError(f"Draft {draft.id} is already {draft.status}")
    if edited_body is not None:
        draft.body = edited_body
    draft.status = DraftStatus.APPROVED if approved else DraftStatus.REJECTED
    draft.reviewed_at = utcnow()
    draft.reviewed_by_id = reviewer_id
    await session.flush()
    return draft


# ---------- Calendar events ----------


async def record_calendar_event(
    session: AsyncSession,
    *,
    title: str,
    start_at: datetime,
    end_at: datetime,
    attendees: list[str],
    google_event_id: str | None = None,
    email_id: int | None = None,
    contact_id: int | None = None,
) -> CalendarEvent:
    if end_at <= start_at:
        raise ValueError("Event end must be after start")
    event = CalendarEvent(
        title=title,
        start_at=start_at,
        end_at=end_at,
        attendees=[normalize_email(a) for a in attendees],
        google_event_id=google_event_id,
        email_id=email_id,
        contact_id=contact_id,
    )
    session.add(event)
    await session.flush()
    return event


# ---------- Audit log ----------


async def log_agent_action(
    session: AsyncSession,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    result: dict[str, Any] | None,
    success: bool,
    email_id: int | None = None,
) -> AgentAction:
    action = AgentAction(
        tool_name=tool_name,
        arguments=arguments,
        result=result,
        success=success,
        email_id=email_id,
    )
    session.add(action)
    await session.flush()
    return action


async def list_agent_actions(session: AsyncSession, email_id: int) -> list[AgentAction]:
    result = await session.scalars(
        select(AgentAction).where(AgentAction.email_id == email_id).order_by(AgentAction.id)
    )
    return list(result)
