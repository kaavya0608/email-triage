"""FastAPI dependencies. Tests swap any of these via `app.dependency_overrides`."""

from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.llm import LLMClient, OllamaLLM
from app.core.config import get_settings
from app.core.security import decode_access_token
from app.db import repository as repo
from app.db.models import User
from app.integrations.base import CalendarProvider, EmailProvider

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    from app.db.session import SessionLocal

    return SessionLocal


async def get_session(
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> AsyncIterator[AsyncSession]:
    async with factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_user(
    session: SessionDep, token: Annotated[str, Depends(oauth2_scheme)]
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    email = decode_access_token(token)
    if email is None:
        raise unauthorized
    user = await repo.get_user_by_email(session, email)
    if user is None or not user.is_active:
        raise unauthorized
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


@lru_cache
def _google_credentials():
    from app.integrations.google_auth import load_credentials

    return load_credentials()


def _google_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"Google is not connected: {exc}",
    )


def get_email_provider() -> EmailProvider:
    from app.integrations.gmail import GmailClient

    try:
        return GmailClient.from_credentials(_google_credentials())
    except Exception as exc:
        raise _google_unavailable(exc) from exc


def get_calendar_provider() -> CalendarProvider:
    from app.integrations.calendar import GoogleCalendarClient

    settings = get_settings()
    try:
        return GoogleCalendarClient.from_credentials(
            _google_credentials(), settings.calendar_id, settings.timezone
        )
    except Exception as exc:
        raise _google_unavailable(exc) from exc


@lru_cache
def get_llm() -> LLMClient:
    return OllamaLLM()
