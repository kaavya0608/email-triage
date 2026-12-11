from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select

from app.api.deps import CurrentUser, SessionDep
from app.api.schemas import Token, UserCreate, UserOut
from app.core.security import create_access_token, hash_password, verify_password
from app.db import repository as repo
from app.db.models import User

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(data: UserCreate, session: SessionDep) -> User:
    """Create the inbox owner's account. Only allowed while no user exists yet,
    so nobody else can sign themselves up later."""
    user_count = await session.scalar(select(func.count()).select_from(User))
    if user_count:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Registration is closed")
    user = await repo.create_user(session, data.email, hash_password(data.password))
    await session.commit()
    return user


@router.post("/token", response_model=Token)
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()], session: SessionDep
) -> Token:
    """OAuth2 password flow. Use your email as the username."""
    user = await repo.get_user_by_email(session, form.username)
    if user is None or not verify_password(form.password, user.hashed_password):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return Token(access_token=create_access_token(user.email))


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> User:
    return user
