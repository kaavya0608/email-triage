"""API tests: real FastAPI app + real routes, with SQLite, a fake LLM and fake Google."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient

from app.agent.llm import FakeLLM
from app.api import deps
from app.core.security import create_access_token
from app.db import repository as repo
from app.integrations.base import IncomingEmail
from app.integrations.fakes import FakeCalendarProvider, FakeEmailProvider
from app.main import app

NOW = datetime.now(UTC)
SENDER = "rahul@zenith.com"
EMAIL = "owner@example.com"
PASSWORD = "s3cret-pass"

SALES = [
    {"intent": "sales_lead", "confidence": 0.95, "reasoning": "pricing"},
    {"contact_name": "Rahul", "company": "Zenith", "summary": "Wants pricing",
     "proposed_slots": []},
    [{"name": "upsert_contact", "args": {"email": SENDER}}],
    {"subject": "Re: Pricing", "body": "Thanks Rahul, pricing attached. Best regards"},
]


@pytest.fixture
def fakes():
    inbox = [IncomingEmail("gm1", "th1", SENDER, "Rahul", "Pricing", "Send pricing please",
                           NOW - timedelta(hours=1))]
    return {"mail": FakeEmailProvider(inbox), "cal": FakeCalendarProvider(), "llm": FakeLLM()}


@pytest.fixture
async def client(session_factory, fakes):
    app.dependency_overrides[deps.get_session_factory] = lambda: session_factory
    app.dependency_overrides[deps.get_email_provider] = lambda: fakes["mail"]
    app.dependency_overrides[deps.get_calendar_provider] = lambda: fakes["cal"]
    app.dependency_overrides[deps.get_llm] = lambda: fakes["llm"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def login(client) -> dict:
    await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})
    resp = await client.post("/auth/token", data={"username": EMAIL, "password": PASSWORD})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def processed_email(client, fakes, headers) -> dict:
    """Sync the fake inbox and run the agent once. Returns the process result."""
    fakes["llm"].push(*SALES)
    ids = (await client.post("/emails/sync", headers=headers)).json()["new_email_ids"]
    return (await client.post(f"/emails/{ids[0]}/process", headers=headers)).json()


# ---------- auth ----------


async def test_register_login_and_me(client):
    headers = await login(client)
    resp = await client.get("/auth/me", headers=headers)
    assert resp.status_code == 200 and resp.json()["email"] == EMAIL


async def test_registration_closed_after_first_user(client):
    await login(client)
    resp = await client.post("/auth/register", json={"email": "x@evil.com",
                                                     "password": "password123"})
    assert resp.status_code == 403


async def test_wrong_password_rejected(client):
    await login(client)
    resp = await client.post("/auth/token", data={"username": EMAIL, "password": "nope-nope"})
    assert resp.status_code == 401


async def test_short_password_rejected(client):
    resp = await client.post("/auth/register", json={"email": EMAIL, "password": "short"})
    assert resp.status_code == 422


@pytest.mark.parametrize("path", ["/emails", "/drafts", "/contacts", "/auth/me"])
async def test_endpoints_require_token(client, path):
    assert (await client.get(path)).status_code == 401


async def test_invalid_and_expired_tokens_rejected(client):
    await login(client)
    bad = {"Authorization": "Bearer not-a-jwt"}
    assert (await client.get("/emails", headers=bad)).status_code == 401
    expired = create_access_token(EMAIL, expires_minutes=-1)
    resp = await client.get("/emails", headers={"Authorization": f"Bearer {expired}"})
    assert resp.status_code == 401


# ---------- emails ----------


async def test_sync_is_idempotent(client):
    headers = await login(client)
    first = (await client.post("/emails/sync", headers=headers)).json()
    second = (await client.post("/emails/sync", headers=headers)).json()
    assert len(first["new_email_ids"]) == 1 and second["new_email_ids"] == []
    listed = (await client.get("/emails?status=new", headers=headers)).json()
    assert listed[0]["sender_email"] == SENDER


async def test_process_email_creates_contact_and_pending_draft(client, fakes):
    headers = await login(client)
    result = await processed_email(client, fakes, headers)
    assert result["status"] == "awaiting_review" and result["intent"] == "sales_lead"

    actions = (await client.get(f"/emails/{result['email_id']}/actions",
                                headers=headers)).json()
    assert [a["tool_name"] for a in actions] == ["upsert_contact", "log_interaction",
                                                 "draft_reply"]
    drafts = (await client.get("/drafts", headers=headers)).json()
    assert len(drafts) == 1 and drafts[0]["status"] == "pending"


async def test_process_unknown_email_404(client):
    headers = await login(client)
    assert (await client.post("/emails/999/process", headers=headers)).status_code == 404


async def test_process_pending_runs_in_background(client, fakes, session_factory):
    headers = await login(client)
    await client.post("/emails/sync", headers=headers)
    fakes["llm"].push(*SALES)
    resp = await client.post("/emails/process-pending", headers=headers)
    assert resp.status_code == 202 and len(resp.json()["queued_email_ids"]) == 1
    async with session_factory() as s:  # background task has finished by now
        email = await repo.get_email(s, resp.json()["queued_email_ids"][0])
        assert email.status == "awaiting_review"


# ---------- drafts (human in the loop) ----------


async def test_approve_saves_gmail_draft_never_sends(client, fakes):
    headers = await login(client)
    result = await processed_email(client, fakes, headers)
    draft_id = result["draft_id"]

    resp = await client.post(f"/drafts/{draft_id}/approve", headers=headers,
                             json={"body": "Edited by a human. Best regards"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "approved" and body["gmail_draft_id"] == "draft-1"
    assert fakes["mail"].drafts[0].body == "Edited by a human. Best regards"
    assert fakes["mail"].drafts[0].thread_id == "th1"

    email = (await client.get(f"/emails/{result['email_id']}", headers=headers)).json()
    assert email["status"] == "done"


async def test_draft_cannot_be_approved_twice(client, fakes):
    headers = await login(client)
    draft_id = (await processed_email(client, fakes, headers))["draft_id"]
    await client.post(f"/drafts/{draft_id}/approve", headers=headers)
    resp = await client.post(f"/drafts/{draft_id}/approve", headers=headers)
    assert resp.status_code == 409
    assert len(fakes["mail"].drafts) == 1


async def test_reject_draft_creates_nothing_in_gmail(client, fakes):
    headers = await login(client)
    draft_id = (await processed_email(client, fakes, headers))["draft_id"]
    resp = await client.post(f"/drafts/{draft_id}/reject", headers=headers)
    assert resp.json()["status"] == "rejected" and fakes["mail"].drafts == []


async def test_gmail_failure_keeps_draft_pending(client, fakes):
    headers = await login(client)
    draft_id = (await processed_email(client, fakes, headers))["draft_id"]

    async def broken(**_):
        raise RuntimeError("token expired")

    fakes["mail"].create_draft = broken
    resp = await client.post(f"/drafts/{draft_id}/approve", headers=headers)
    assert resp.status_code == 502
    assert (await client.get(f"/drafts/{draft_id}", headers=headers)).json()["status"] \
        == "pending"


# ---------- CRM ----------


async def test_contacts_list_and_timeline(client, fakes):
    headers = await login(client)
    await processed_email(client, fakes, headers)
    contacts = (await client.get("/contacts", headers=headers)).json()
    assert contacts[0]["email"] == SENDER and contacts[0]["status"] == "lead"
    assert contacts[0]["name"] == "Rahul"

    detail = (await client.get(f"/contacts/{contacts[0]['id']}", headers=headers)).json()
    kinds = [i["kind"] for i in detail["interactions"]]
    assert "email_received" in kinds and "reply_drafted" in kinds


async def test_unknown_contact_404(client):
    headers = await login(client)
    assert (await client.get("/contacts/42", headers=headers)).status_code == 404
