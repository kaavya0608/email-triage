"""Human-in-the-loop review. Approving saves the reply as a Gmail DRAFT; it is
never sent by this system. The human sends it from Gmail themselves."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import CurrentUser, SessionDep, get_email_provider
from app.api.schemas import DraftApprove, DraftOut
from app.db import repository as repo
from app.db.models import Draft, DraftStatus, EmailStatus, InteractionKind
from app.integrations.base import EmailProvider

router = APIRouter(prefix="/drafts", tags=["drafts"])


async def _get_pending(session, draft_id: int) -> Draft:
    draft = await repo.get_draft(session, draft_id)
    if draft is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    if draft.status != DraftStatus.PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Draft is already {draft.status}")
    return draft


@router.get("", response_model=list[DraftOut])
async def list_drafts(
    _: CurrentUser, session: SessionDep,
    status_filter: Annotated[DraftStatus | None, Query(alias="status")] = DraftStatus.PENDING,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    return await repo.list_drafts(session, status=status_filter, limit=limit)


@router.get("/{draft_id}", response_model=DraftOut)
async def get_draft(draft_id: int, _: CurrentUser, session: SessionDep):
    draft = await repo.get_draft(session, draft_id)
    if draft is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    return draft


@router.post("/{draft_id}/approve", response_model=DraftOut)
async def approve_draft(
    draft_id: int,
    user: CurrentUser,
    session: SessionDep,
    provider: Annotated[EmailProvider, Depends(get_email_provider)],
    data: DraftApprove | None = None,
):
    """Approve (optionally with edited text) and save it to Gmail as a draft."""
    draft = await _get_pending(session, draft_id)
    email = await repo.get_email(session, draft.email_id)
    body = data.body if data and data.body else draft.body

    try:
        gmail_draft_id = await provider.create_draft(
            to=draft.to_address, subject=draft.subject, body=body, thread_id=email.thread_id
        )
    except Exception as exc:  # Google down / token expired: leave the draft pending
        raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                            f"Could not save the draft to Gmail: {exc}") from exc

    await repo.review_draft(session, draft, approved=True, reviewer_id=user.id,
                            edited_body=body if body != draft.body else None)
    draft.gmail_draft_id = gmail_draft_id
    await repo.update_email(session, email, status=EmailStatus.DONE)
    if email.contact_id:
        await repo.log_interaction(session, email.contact_id, InteractionKind.REPLY_APPROVED,
                                   "Reply approved and saved as a Gmail draft", email.id)
    await session.commit()
    return draft


@router.post("/{draft_id}/reject", response_model=DraftOut)
async def reject_draft(draft_id: int, user: CurrentUser, session: SessionDep):
    draft = await _get_pending(session, draft_id)
    await repo.review_draft(session, draft, approved=False, reviewer_id=user.id)
    email = await repo.get_email(session, draft.email_id)
    await repo.update_email(session, email, status=EmailStatus.DONE)
    await session.commit()
    return draft
