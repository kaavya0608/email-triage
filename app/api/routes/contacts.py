from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import CurrentUser, SessionDep
from app.api.schemas import ContactDetail, ContactOut, InteractionOut
from app.db import repository as repo

router = APIRouter(prefix="/contacts", tags=["crm"])


@router.get("", response_model=list[ContactOut])
async def list_contacts(
    _: CurrentUser, session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    return await repo.list_contacts(session, limit=limit, offset=offset)


@router.get("/{contact_id}", response_model=ContactDetail)
async def get_contact(contact_id: int, _: CurrentUser, session: SessionDep) -> ContactDetail:
    contact = await repo.get_contact(session, contact_id)
    if contact is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Contact not found")
    interactions = await repo.list_interactions(session, contact_id)
    return ContactDetail(
        **ContactOut.model_validate(contact).model_dump(),
        interactions=[InteractionOut.model_validate(i) for i in interactions],
    )
