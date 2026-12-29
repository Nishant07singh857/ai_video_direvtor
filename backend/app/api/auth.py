"""Authentication API (P0.1): Register, Login, Logout (JTI revocation), Current User.

Design choice: 30-minute access token expiry with explicit server-side JTI revocation on logout
(stored in Redis when available, with process-local TTL fallback), paired with HttpOnly SameSite=Lax
cookie auth and double-submit X-CSRF-Token protection for cookie-authenticated mutations.
"""

from __future__ import annotations

import secrets
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from sqlalchemy.exc import IntegrityError

from app.core.database import db_error_http_exception, get_db
from app.core.dependencies import get_current_user, oauth2_scheme
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    create_password_reset_token,
    get_password_hash_async,
    revoke_token,
    verify_password_async,
    verify_password_reset_token,
)
from app.models import User
from app.schemas import Token, UserCreate, UserResponse

router = APIRouter()


@router.post("/auth/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(user_data: UserCreate, db: AsyncSession = Depends(get_db)):
    email_norm = user_data.email.strip().lower()
    # Hash first, off the event loop and before any DB transaction opens, so
    # ~1s of bcrypt CPU never holds a pooled connection / SQLite write lock.
    hashed_password = await get_password_hash_async(user_data.password)
    try:
        result = await db.execute(select(User).where(User.email == email_norm))
        if result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already registered",  # deliberate UX tradeoff (L-1): login stays generic+timing-safe
            )
        user = User(
            email=email_norm,
            hashed_password=hashed_password,
            full_name=user_data.full_name,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    except HTTPException:
        await db.rollback()
        raise
    except IntegrityError as exc:
        # Concurrent registration of the same email won the race.
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        ) from exc
    except Exception as exc:
        await db.rollback()
        raise db_error_http_exception(exc, "register") from exc

    return user


@router.post("/auth/login", response_model=Token)
async def login(
    response: Response,
    username: str = Form(...),
    password: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    email_norm = username.strip().lower()
    try:
        result = await db.execute(select(User).where(User.email == email_norm))
        user = result.scalar_one_or_none()
    except Exception as exc:
        await db.rollback()
        raise db_error_http_exception(exc, "login") from exc
    # Always run one bcrypt verify (against a dummy hash for unknown emails),
    # off the event loop, so timing reveals neither account existence nor
    # blocks other requests.
    password_ok = await verify_password_async(
        password, user.hashed_password if user else DUMMY_PASSWORD_HASH
    )
    if not user or not user.is_active or not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token = create_access_token(subject=str(user.id), token_version=int(user.token_version or 0))
    csrf_token = secrets.token_urlsafe(32)
    is_prod = settings.ENVIRONMENT.strip().lower() in {"production", "prod"}

    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        samesite="lax",
        secure=is_prod,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )
    response.set_cookie(
        key="csrf_token",
        value=csrf_token,
        httponly=False,
        samesite="lax",
        secure=is_prod,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )
    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/auth/logout")
async def logout(
    request: Request,
    response: Response,
    token: Optional[str] = Depends(oauth2_scheme),
):
    raw_token = token or request.cookies.get("access_token")
    await revoke_token(raw_token)
    is_prod = settings.ENVIRONMENT.strip().lower() in {"production", "prod"}
    response.delete_cookie(
        key="access_token",
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_prod,
    )
    response.delete_cookie(
        key="csrf_token",
        path="/",
        httponly=False,
        samesite="lax",
        secure=is_prod,
    )
    return {"status": "logged_out"}


@router.get("/auth/me", response_model=UserResponse)
async def get_me(current_user: User = Depends(get_current_user)):
    return current_user


class _NewPasswordMixin(BaseModel):
    new_password: str = Field(..., min_length=8)

    @field_validator("new_password")
    @classmethod
    def _within_bcrypt_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("password must be at most 72 bytes")
        return value


class ChangePasswordRequest(_NewPasswordMixin):
    current_password: str = Field(..., min_length=1)


class PasswordResetRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)


class PasswordResetConfirm(_NewPasswordMixin):
    email: str = Field(..., min_length=3, max_length=255)
    token: str = Field(..., min_length=10, max_length=4096)


@router.post("/auth/change-password")
async def change_password(
    body: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Change password; every existing session (incl. this one) is revoked
    via token_version bump, so the client must log in again."""
    if not await verify_password_async(body.current_password, current_user.hashed_password):
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    current_user.hashed_password = await get_password_hash_async(body.new_password)
    current_user.token_version = int(current_user.token_version or 0) + 1
    await db.commit()
    return {"status": "password_changed", "sessions_revoked": True}


@router.post("/auth/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
async def request_password_reset(
    body: PasswordResetRequest, db: AsyncSession = Depends(get_db)
):
    """Request a password-reset token.

    No mail transport is configured in this codebase, so delivery is
    honest about it: in development/test the token is returned directly
    (local self-hosted recovery); in staging/production this returns
    501 for every address (no enumeration) until an operator wires a
    mail/webhook delivery channel. The confirm endpoint below is fully
    functional in all environments for operator-issued tokens.
    """
    env = settings.ENVIRONMENT.strip().lower()
    if env not in {"development", "test", "testing"}:
        raise HTTPException(
            status_code=501,
            detail="Password reset delivery is not configured on this "
                   "deployment; contact the operator to reset your password.",
        )
    email_norm = body.email.strip().lower()
    user = (
        await db.execute(select(User).where(User.email == email_norm))
    ).scalar_one_or_none()
    # Generic response shape either way; token only present when the
    # account exists (dev/test only, see docstring).
    result: dict = {"status": "accepted", "delivery": "dev_only_token_returned"}
    if user is not None and user.is_active:
        result["reset_token"] = create_password_reset_token(user.id, user.hashed_password)
        result["expires_in_minutes"] = settings.PASSWORD_RESET_TOKEN_EXPIRE_MINUTES
    return result


@router.post("/auth/password-reset/confirm")
async def confirm_password_reset(
    body: PasswordResetConfirm, db: AsyncSession = Depends(get_db)
):
    """Consume a reset token. Tokens are bound to the password hash at
    issuance, so a used/superseded token cannot be replayed; all
    sessions are revoked via token_version."""
    email_norm = body.email.strip().lower()
    user = (
        await db.execute(select(User).where(User.email == email_norm))
    ).scalar_one_or_none()
    subject = (
        verify_password_reset_token(body.token, user.hashed_password)
        if user is not None
        else None
    )
    if user is None or subject != str(user.id) or not user.is_active:
        raise HTTPException(status_code=400, detail="Reset token is invalid or expired")
    user.hashed_password = await get_password_hash_async(body.new_password)
    user.token_version = int(user.token_version or 0) + 1
    await db.commit()
    return {"status": "password_reset", "sessions_revoked": True}
