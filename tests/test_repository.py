from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from app.db import repository as repo
from app.db.models import ContactStatus, DraftStatus, EmailStatus, InteractionKind

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


async def _email(session, gmail_id="g1", sender="Alice@Example.com"):
    email, _ = await repo.save_email(
        session,
        gmail_id=gmail_id,
        sender_email=sender,
        subject="Hello",
        body="Can we meet?",
        received_at=NOW,
    )
    return email


# ---------- contacts ----------


async def test_upsert_contact_creates_new(session):
    contact, created = await repo.upsert_contact(session, "Bob@Acme.com", name="Bob")
    assert created is True
    assert contact.id is not None
    assert contact.email == "bob@acme.com"  # normalised
    assert contact.last_contacted_at is not None


async def test_upsert_contact_updates_without_wiping_fields(session):
    await repo.upsert_contact(session, "bob@acme.com", name="Bob", company="Acme")
    contact, created = await repo.upsert_contact(
        session, "BOB@acme.com", company=None, status=ContactStatus.LEAD
    )
    assert created is False
    assert contact.company == "Acme"  # not overwritten by None
    assert contact.status == ContactStatus.LEAD


async def test_upsert_contact_appends_notes(session):
    await repo.upsert_contact(session, "c@x.com", notes="first")
    contact, _ = await repo.upsert_contact(session, "c@x.com", notes="second")
    assert contact.notes == "first\nsecond"


async def test_contact_email_is_unique(session):
    session.add(repo.Contact(email="dup@x.com"))
    session.add(repo.Contact(email="dup@x.com"))
    with pytest.raises(IntegrityError):
        await session.flush()


# ---------- emails ----------


async def test_save_email_is_idempotent(session):
    first, created1 = await repo.save_email(
        session, gmail_id="m1", sender_email="a@x.com", subject="s", body="b", received_at=NOW
    )
    second, created2 = await repo.save_email(
        session, gmail_id="m1", sender_email="a@x.com", subject="s", body="b", received_at=NOW
    )
    assert created1 is True and created2 is False
    assert first.id == second.id
    assert first.status == EmailStatus.NEW


async def test_list_emails_filters_by_status(session):
    e1 = await _email(session, "g1")
    await _email(session, "g2")
    await repo.update_email(session, e1, status=EmailStatus.DONE)
    done = await repo.list_emails(session, status=EmailStatus.DONE)
    assert [e.gmail_id for e in done] == ["g1"]


async def test_update_email_rejects_unknown_fields(session):
    email = await _email(session)
    with pytest.raises(ValueError):
        await repo.update_email(session, email, body="hacked")


# ---------- interactions ----------


async def test_log_and_list_interactions(session):
    contact, _ = await repo.upsert_contact(session, "a@x.com")
    email = await _email(session)
    await repo.log_interaction(
        session, contact.id, InteractionKind.EMAIL_RECEIVED, "Asked for a meeting", email.id
    )
    items = await repo.list_interactions(session, contact.id)
    assert len(items) == 1 and items[0].summary == "Asked for a meeting"


# ---------- drafts ----------


async def test_draft_approve_flow(session):
    email = await _email(session)
    draft = await repo.create_draft(session, email.id, "A@x.com", "Re: Hello", "Sure!")
    assert draft.status == DraftStatus.PENDING

    await repo.review_draft(session, draft, approved=True, reviewer_id=None, edited_body="Yes!")
    assert draft.status == DraftStatus.APPROVED
    assert draft.body == "Yes!"
    assert draft.reviewed_at is not None


async def test_draft_cannot_be_reviewed_twice(session):
    email = await _email(session)
    draft = await repo.create_draft(session, email.id, "a@x.com", "Re", "Hi")
    await repo.review_draft(session, draft, approved=False, reviewer_id=None)
    assert draft.status == DraftStatus.REJECTED
    with pytest.raises(repo.InvalidStateError):
        await repo.review_draft(session, draft, approved=True, reviewer_id=None)


async def test_list_drafts_pending_only(session):
    email = await _email(session)
    d1 = await repo.create_draft(session, email.id, "a@x.com", "Re", "1")
    await repo.create_draft(session, email.id, "a@x.com", "Re", "2")
    await repo.review_draft(session, d1, approved=True, reviewer_id=None)
    pending = await repo.list_drafts(session, status=DraftStatus.PENDING)
    assert [d.body for d in pending] == ["2"]


# ---------- calendar + audit ----------


async def test_record_calendar_event(session):
    event = await repo.record_calendar_event(
        session,
        title="Intro call",
        start_at=NOW,
        end_at=NOW + timedelta(minutes=30),
        attendees=["Bob@Acme.com"],
    )
    assert event.id is not None
    assert event.attendees == ["bob@acme.com"]


async def test_calendar_event_end_must_be_after_start(session):
    with pytest.raises(ValueError):
        await repo.record_calendar_event(
            session, title="Bad", start_at=NOW, end_at=NOW, attendees=[]
        )


async def test_agent_action_audit_log(session):
    email = await _email(session)
    await repo.log_agent_action(
        session,
        tool_name="upsert_contact",
        arguments={"email": "a@x.com"},
        result={"contact_id": 1},
        success=True,
        email_id=email.id,
    )
    actions = await repo.list_agent_actions(session, email.id)
    assert len(actions) == 1
    assert actions[0].arguments == {"email": "a@x.com"}


async def test_create_and_get_user(session):
    await repo.create_user(session, "Admin@Example.com", "hashed")
    user = await repo.get_user_by_email(session, "admin@example.com")
    assert user is not None and user.is_active
