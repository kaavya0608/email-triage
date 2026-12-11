"""Integration tests against a REAL PostgreSQL database (not SQLite).

They run the Alembic migrations, then drive the full API flow on Postgres.
Uses a separate database so real CRM data is never touched:

    TEST_DATABASE_URL (default: postgresql+asyncpg://triage:triage@localhost:5433/triage_test)

Skipped automatically if that database isn't reachable. In CI, GitHub Actions
starts a Postgres service so these always run there.
"""

import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.agent.llm import FakeLLM
from app.api import deps
from app.core.config import get_settings
from app.integrations.base import IncomingEmail
from app.integrations.fakes import FakeCalendarProvider, FakeEmailProvider
from app.main import app

pytestmark = pytest.mark.postgres

TEST_URL = os.getenv(
    "TEST_DATABASE_URL", "postgresql+asyncpg://triage:triage@localhost:5433/triage_test"
)
TABLES = {"users", "contacts", "emails", "interactions", "drafts", "calendar_events",
          "agent_actions"}


async def _reachable() -> bool:
    engine = create_async_engine(TEST_URL, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
    finally:
        await engine.dispose()


def _alembic(monkeypatch, action: str, revision: str) -> None:
    # alembic/env.py reads the URL from settings, so point settings at the test DB.
    monkeypatch.setattr(get_settings(), "database_url", TEST_URL)
    cfg = Config("alembic.ini")
    getattr(command, action)(cfg, revision)


@pytest.fixture
def migrated_db(monkeypatch):
    if not asyncio.run(_reachable()):
        pytest.skip(f"Postgres test database not reachable at {TEST_URL}")
    _alembic(monkeypatch, "downgrade", "base")
    _alembic(monkeypatch, "upgrade", "head")
    yield TEST_URL
    _alembic(monkeypatch, "downgrade", "base")


def test_migrations_create_all_tables_and_downgrade_cleanly(migrated_db, monkeypatch):
    async def table_names():
        engine = create_async_engine(migrated_db, poolclass=NullPool)
        async with engine.connect() as conn:
            names = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
        await engine.dispose()
        return names

    assert TABLES <= asyncio.run(table_names())
    _alembic(monkeypatch, "downgrade", "base")
    assert not (TABLES & asyncio.run(table_names()))
    _alembic(monkeypatch, "upgrade", "head")  # leave it migrated for the teardown


def test_full_api_flow_on_postgres(migrated_db):
    """register -> login -> sync -> process -> approve, all against real Postgres."""
    sender = "arjun@lumen.io"
    inbox = [IncomingEmail("pg-1", "th-1", sender, "Arjun", "Pricing",
                           "Please send pricing for 20 seats.",
                           datetime.now(UTC) - timedelta(hours=1))]
    mail, llm = FakeEmailProvider(inbox), FakeLLM([
        {"intent": "sales_lead", "confidence": 0.93, "reasoning": "pricing"},
        {"contact_name": "Arjun", "company": "Lumen", "summary": "Wants pricing",
         "proposed_slots": []},
        [{"name": "upsert_contact", "args": {"email": sender}}],
        {"subject": "Re: Pricing", "body": "Hi Arjun, pricing attached. Best regards"},
    ])

    async def scenario():
        engine = create_async_engine(migrated_db, poolclass=NullPool)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        app.dependency_overrides[deps.get_session_factory] = lambda: factory
        app.dependency_overrides[deps.get_email_provider] = lambda: mail
        app.dependency_overrides[deps.get_calendar_provider] = FakeCalendarProvider
        app.dependency_overrides[deps.get_llm] = lambda: llm
        try:
            async with AsyncClient(transport=ASGITransport(app=app),
                                   base_url="http://test") as c:
                creds = {"email": "owner@example.com", "password": "pg-test-pass"}
                assert (await c.post("/auth/register", json=creds)).status_code == 201
                token = (await c.post("/auth/token", data={
                    "username": creds["email"], "password": creds["password"]})
                ).json()["access_token"]
                h = {"Authorization": f"Bearer {token}"}

                email_id = (await c.post("/emails/sync", headers=h)).json()["new_email_ids"][0]
                result = (await c.post(f"/emails/{email_id}/process", headers=h)).json()
                assert result["status"] == "awaiting_review", result

                approved = (await c.post(f"/drafts/{result['draft_id']}/approve",
                                         headers=h)).json()
                assert approved["status"] == "approved"
                assert mail.drafts and mail.drafts[0].thread_id == "th-1"

                contact = (await c.get("/contacts", headers=h)).json()[0]
                assert (contact["name"], contact["status"]) == ("Arjun", "lead")
                detail = (await c.get(f"/contacts/{contact['id']}", headers=h)).json()
                assert "reply_approved" in [i["kind"] for i in detail["interactions"]]
        finally:
            app.dependency_overrides.clear()
            await engine.dispose()

    asyncio.run(scenario())


def test_postgres_enforces_unique_gmail_id(migrated_db):
    async def scenario():
        engine = create_async_engine(migrated_db, poolclass=NullPool)
        try:
            async with engine.begin() as conn:
                insert = text(
                    "INSERT INTO emails (gmail_id, sender_email, subject, body, received_at,"
                    " status, injection_flagged, created_at) VALUES (:g, 'a@b.com', 's', 'b',"
                    " now(), 'new', false, now())")
                await conn.execute(insert, {"g": "dup"})
                with pytest.raises(Exception, match="unique|duplicate"):
                    await conn.execute(insert, {"g": "dup"})
        finally:
            await engine.dispose()

    asyncio.run(scenario())
