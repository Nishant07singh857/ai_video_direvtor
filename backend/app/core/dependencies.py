"""Shared FastAPI dependencies for authentication (Bearer or HttpOnly Cookie) and RBAC."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import is_jti_revoked, verify_token
from app.models import Project, User


oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/login",
    auto_error=False,
)


def _credentials_exception() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Decode a Bearer header or HttpOnly session cookie, enforce JTI revocation, and require an active user."""
    raw_token = token or request.cookies.get("access_token")
    if not raw_token:
        raise _credentials_exception()

    payload = verify_token(raw_token)
    if not payload:
        raise _credentials_exception()
    subject = payload.get("sub")
    jti = payload.get("jti")
    if not subject or await is_jti_revoked(jti):
        raise _credentials_exception()
    try:
        user_id = UUID(str(subject))
    except (TypeError, ValueError):
        raise _credentials_exception()

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise _credentials_exception()
    if int(payload.get("tv") or 0) != int(getattr(user, "token_version", 0) or 0):
        raise _credentials_exception()
    return user


async def require_superuser(
    current_user: User = Depends(get_current_user),
) -> User:
    """Require administrative superuser privileges."""
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superuser privileges required",
        )
    return current_user


ROLE_RANK = {
    "viewer": 1,
    "reviewer": 2,
    "editor": 3,
    "admin": 4,
    "owner": 5,
}


async def resolve_project_role(
    project_id: UUID,
    user_id: UUID,
    db: AsyncSession,
) -> tuple[Optional[Project], Optional[str]]:
    """Resolve effective project role for an owner or invited collaborator."""
    from app.models.collaboration import ProjectCollaborator

    project = (
        await db.execute(select(Project).where(Project.id == project_id))
    ).scalar_one_or_none()
    if project is None:
        return None, None
    if project.user_id == user_id:
        return project, "owner"

    collab = (
        await db.execute(
            select(ProjectCollaborator).where(
                ProjectCollaborator.project_id == project_id,
                ProjectCollaborator.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if collab is None:
        return project, None
    return project, str(collab.role).lower()


async def require_project_role(
    project_id: UUID,
    user_id: UUID,
    db: AsyncSession,
    min_role: str = "viewer",
) -> tuple[Project, str]:
    """Require at least `min_role` on `project_id` (404 for non-members, 403 for insufficient role)."""
    project, role = await resolve_project_role(project_id, user_id, db)
    if project is None or role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    if ROLE_RANK.get(role, 0) < ROLE_RANK.get(min_role, 1):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires {min_role} role or higher (current: {role})",
        )
    return project, role


async def get_owned_project(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Project:
    """Load a project only when it belongs to the authenticated user."""

    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.user_id == current_user.id,
        )
    )
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project
