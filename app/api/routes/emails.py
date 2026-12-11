from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.graph import AgentDeps
from app.agent.llm import LLMClient
from app.agent.runner import process_email, sync_inbox
from app.api.deps import (
    CurrentUser,
    SessionDep,
    get_calendar_provider,
    get_email_provider,
    get_llm,
    get_session_factory,
)
from app.api.schemas import ActionOut, EmailDetail, EmailOut, ProcessOut, QueuedOut, SyncResult
from app.core.config import get_settings
from app.db import repository as repo
from app.db.models import EmailStatus
from app.integrations.base import CalendarProvider, EmailProvider

router = APIRouter(prefix="/emails", tags=["emails"])

LLMDep = Annotated[LLMClient, Depends(get_llm)]
CalendarDep = Annotated[CalendarProvider, Depends(get_calendar_provider)]
EmailProviderDep = Annotated[EmailProvider, Depends(get_email_provider)]


def _deps(session: AsyncSession, llm: LLMClient, calendar: CalendarProvider) -> AgentDeps:
    return AgentDeps(llm=llm, session=session, calendar=calendar,
                     timezone=get_settings().timezone)


@router.post("/sync", response_model=SyncResult)
async def sync(
    _: CurrentUser, session: SessionDep, provider: EmailProviderDep,
    max_results: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SyncResult:
    """Fetch new messages from Gmail (GMAIL_QUERY) and store them. Safe to repeat."""
    ids = await sync_inbox(session, provider, get_settings().gmail_query, max_results)
    return SyncResult(new_email_ids=ids)


@router.get("", response_model=list[EmailOut])
async def list_emails(
    _: CurrentUser, session: SessionDep,
    status_filter: Annotated[EmailStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return await repo.list_emails(session, status=status_filter, limit=limit)


@router.get("/{email_id}", response_model=EmailDetail)
async def get_email(email_id: int, _: CurrentUser, session: SessionDep):
    email = await repo.get_email(session, email_id)
    if email is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Email not found")
    return email


@router.get("/{email_id}/actions", response_model=list[ActionOut])
async def get_email_actions(email_id: int, _: CurrentUser, session: SessionDep):
    """Audit log: every tool the agent called for this email."""
    if await repo.get_email(session, email_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Email not found")
    return await repo.list_agent_actions(session, email_id)


@router.post("/{email_id}/process", response_model=ProcessOut)
async def process_one(
    email_id: int, _: CurrentUser, session: SessionDep, llm: LLMDep, calendar: CalendarDep
) -> ProcessOut:
    """Run the agent on one email now and return what it did."""
    if await repo.get_email(session, email_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Email not found")
    result = await process_email(_deps(session, llm, calendar), email_id)
    return ProcessOut(**result.__dict__)


async def _process_in_background(
    factory: async_sessionmaker[AsyncSession], llm: LLMClient, calendar: CalendarProvider,
    email_ids: list[int],
) -> None:
    # A background task outlives the request, so it opens its own session.
    async with factory() as session:
        deps = _deps(session, llm, calendar)
        for email_id in email_ids:
            await process_email(deps, email_id)


@router.post("/process-pending", response_model=QueuedOut,
             status_code=status.HTTP_202_ACCEPTED)
async def process_pending(
    _: CurrentUser, session: SessionDep, background: BackgroundTasks, llm: LLMDep,
    calendar: CalendarDep,
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> QueuedOut:
    """Queue every NEW email for processing in the background."""
    pending = await repo.list_emails(session, status=EmailStatus.NEW, limit=limit)
    ids = [e.id for e in reversed(pending)]  # oldest first
    background.add_task(_process_in_background, factory, llm, calendar, ids)
    return QueuedOut(queued_email_ids=ids)
