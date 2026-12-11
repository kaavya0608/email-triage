"""Entry points used by the API and CLI: sync the inbox, process emails."""

from dataclasses import dataclass, field
from typing import Any

from app.agent.graph import AgentDeps, build_graph
from app.db import repository as repo
from app.db.models import Email, EmailStatus
from app.integrations.base import EmailProvider, IncomingEmail


@dataclass
class ProcessResult:
    email_id: int
    status: str
    intent: str | None = None
    confidence: float | None = None
    injection_flags: list[str] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    draft_id: int | None = None
    notes: list[str] = field(default_factory=list)


def to_incoming(row: Email) -> IncomingEmail:
    return IncomingEmail(
        gmail_id=row.gmail_id, thread_id=row.thread_id, sender_email=row.sender_email,
        sender_name=row.sender_name, subject=row.subject, body=row.body,
        received_at=row.received_at,
    )


async def sync_inbox(session, provider: EmailProvider, query: str, max_results: int = 20
                     ) -> list[int]:
    """Fetch new messages and store them. Returns ids of newly stored emails."""
    new_ids = []
    for msg in await provider.list_new_messages(query, max_results=max_results):
        row, created = await repo.save_email(
            session, gmail_id=msg.gmail_id, thread_id=msg.thread_id,
            sender_email=msg.sender_email, sender_name=msg.sender_name,
            subject=msg.subject, body=msg.body, received_at=msg.received_at)
        if created:
            new_ids.append(row.id)
    await session.commit()
    return new_ids


async def process_email(deps: AgentDeps, email_id: int) -> ProcessResult:
    """Run the agent on one stored email. All DB writes commit together, or none do."""
    session = deps.session
    row = await repo.get_email(session, email_id)
    if row is None:
        raise LookupError(f"email {email_id} not found")
    if row.status not in (EmailStatus.NEW, EmailStatus.FAILED):
        return ProcessResult(email_id=email_id, status=row.status, intent=row.intent,
                             notes=["already processed"])

    incoming = to_incoming(row)
    graph = build_graph(deps)
    try:
        state = await graph.ainvoke({"email": incoming, "email_id": email_id})
        await session.commit()
    except Exception as exc:
        await session.rollback()
        row = await repo.get_email(session, email_id)
        await repo.update_email(session, row, status=EmailStatus.FAILED,
                                error=f"{type(exc).__name__}: {exc}"[:2000])
        await session.commit()
        return ProcessResult(email_id=email_id, status=EmailStatus.FAILED,
                             notes=[f"{type(exc).__name__}: {exc}"])

    c = state.get("classification")
    return ProcessResult(
        email_id=email_id,
        status=state["status"],
        intent=c.intent if c else None,
        confidence=c.confidence if c else None,
        injection_flags=state.get("injection_flags", []),
        actions=state.get("executed", []),
        draft_id=state.get("draft_id"),
        notes=state.get("notes", []),
    )
