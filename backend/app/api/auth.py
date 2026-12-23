"""Authentication API (P0.1): Register, Login, Logout (JTI revocation), Current User.

Design choice: 30-minute access token expiry with explicit server-side JTI revocation on logout
(stored in Redis when available, with process-local TTL fallback), paired with HttpOnly SameSite=Lax
cookie auth and double-submit X-CSRF-Token protection for cookie-authenticated mutations.
"""

from __future__ import annotations

import secrets
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from sqlalchemy.exc import IntegrityError

from app.core.database import db_error_http_exception, get_db
from app.core.dependencies import get_current_user, oauth2_scheme
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    get_password_hash_async,
    revoke_token,
    verify_password_async,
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
                detail="Email already registered",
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

    access_token = create_access_token(subject=str(user.id))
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
