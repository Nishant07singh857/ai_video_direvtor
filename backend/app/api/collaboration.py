"""Collaboration & Review Links API — Phase 30 & 31."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Dict, Optional, Set
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import database
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.security import decode_access_token, get_password_hash, verify_password
from app.models import Project, User
from app.models.collaboration import CollaboratorCursor, ProjectLock
from app.models.phase4 import Timeline
from app.models.portal import ReviewLink
from app.models.review import ReviewComment, ReviewStatus

router = APIRouter()


def _parse_uuid(value: str, label: str = "UUID") -> UUID:
    try:
        return UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid {label}") from exc


class CommentIn(BaseModel):
    text: str
    timestamp_seconds: float = 0.0
    x_coord: Optional[float] = None
    y_coord: Optional[float] = None


class CommentStatusUpdate(BaseModel):
    status: ReviewStatus


class ReviewLinkCreate(BaseModel):
    password: Optional[str] = Field(None, min_length=1, max_length=128)
    expires_in_hours: Optional[int] = Field(168, ge=1, le=8760)


class PublicReviewFeedbackIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    timestamp_seconds: float = Field(0.0, ge=0.0)
    decision: Optional[ReviewStatus] = None
    password: Optional[str] = None


async def _get_project_or_404(project_id: str, user_id: UUID, db: AsyncSession) -> Project:
    proj_uuid = _parse_uuid(project_id, "project_id")
    result = await db.execute(
        select(Project).where(Project.id == proj_uuid, Project.user_id == user_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


async def _validate_review_link(
    db: AsyncSession, token: str, password: Optional[str]
) -> ReviewLink:
    link_uuid = _parse_uuid(token, "review token")
    link = (
        await db.execute(select(ReviewLink).where(ReviewLink.id == link_uuid))
    ).scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=404, detail="Review link not found")

    if link.expires_at is not None:
        exp = link.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if exp < datetime.now(UTC):
            raise HTTPException(status_code=410, detail="Review link has expired")

    if link.password_hash:
        if not password or not verify_password(password, link.password_hash):
            raise HTTPException(status_code=401, detail="Review link password required or invalid")
    return link


# ── Timestamped Comments (Authenticated) ─────────────────────────────────────

@router.post("/projects/{project_id}/comments", status_code=201)
async def post_comment(
    project_id: str,
    body: CommentIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await _get_project_or_404(project_id, current_user.id, db)

    comment = ReviewComment(
        project_id=project.id,
        user_id=current_user.id,
        text=body.text,
        timestamp=body.timestamp_seconds,
        x_coord=body.x_coord,
        y_coord=body.y_coord,
        status=ReviewStatus.PENDING,
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)

    return {
        "id": str(comment.id),
        "project_id": str(comment.project_id),
        "author": current_user.full_name or current_user.email,
        "text": comment.text,
        "timestamp_seconds": comment.timestamp or 0.0,
        "status": comment.status.value,
        "created_at": comment.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/comments")
async def list_comments(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await _get_project_or_404(project_id, current_user.id, db)

    comments = (
        await db.execute(
            select(ReviewComment)
            .where(ReviewComment.project_id == project.id)
            .order_by(ReviewComment.timestamp)
        )
    ).scalars().all()

    return [
        {
            "id": str(c.id),
            "project_id": str(c.project_id),
            "author": (
                current_user.full_name or current_user.email
                if c.user_id and str(c.user_id) == str(current_user.id)
                else "Reviewer"
            ),
            "text": c.text,
            "timestamp_seconds": c.timestamp or 0.0,
            "status": c.status.value,
            "created_at": c.created_at.isoformat(),
        }
        for c in comments
    ]


@router.patch("/projects/{project_id}/comments/{comment_id}")
async def update_comment_status(
    project_id: str,
    comment_id: str,
    body: CommentStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await _get_project_or_404(project_id, current_user.id, db)
    comment_uuid = _parse_uuid(comment_id, "comment_id")

    comment = (
        await db.execute(
            select(ReviewComment).where(
                ReviewComment.id == comment_uuid,
                ReviewComment.project_id == project.id,
            )
        )
    ).scalar_one_or_none()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")

    comment.status = body.status
    await db.commit()
    return {"id": str(comment.id), "status": comment.status.value}


@router.delete("/projects/{project_id}/comments/{comment_id}", status_code=204)
async def delete_comment(
    project_id: str,
    comment_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await _get_project_or_404(project_id, current_user.id, db)
    comment_uuid = _parse_uuid(comment_id, "comment_id")

    comment = (
        await db.execute(
            select(ReviewComment).where(
                ReviewComment.id == comment_uuid,
                ReviewComment.project_id == project.id,
            )
        )
    ).scalar_one_or_none()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")

    await db.delete(comment)
    await db.commit()


# ── Review Links & Approval Workflow (Phase 31) ──────────────────────────────

@router.post("/projects/{project_id}/review-links", status_code=201)
async def create_review_link(
    project_id: str,
    body: ReviewLinkCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await _get_project_or_404(project_id, current_user.id, db)
    pwd_hash = get_password_hash(body.password) if body.password else None
    expires_at = (
        datetime.now(UTC) + timedelta(hours=body.expires_in_hours)
        if body.expires_in_hours
        else None
    )
    link = ReviewLink(
        project_id=project.id,
        password_hash=pwd_hash,
        expires_at=expires_at,
    )
    db.add(link)
    await db.commit()
    await db.refresh(link)

    return {
        "id": str(link.id),
        "token": str(link.id),
        "project_id": str(link.project_id),
        "has_password": bool(link.password_hash),
        "expires_at": link.expires_at.isoformat() if link.expires_at else None,
        "review_path": f"/api/v1/collaboration/review/{link.id}",
        "created_at": link.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/review-links")
async def list_review_links(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await _get_project_or_404(project_id, current_user.id, db)
    links = (
        await db.execute(
            select(ReviewLink)
            .where(ReviewLink.project_id == project.id)
            .order_by(ReviewLink.created_at.desc())
        )
    ).scalars().all()
    return {
        "links": [
            {
                "id": str(lk.id),
                "token": str(lk.id),
                "has_password": bool(lk.password_hash),
                "expires_at": lk.expires_at.isoformat() if lk.expires_at else None,
                "review_path": f"/api/v1/collaboration/review/{lk.id}",
                "created_at": lk.created_at.isoformat(),
            }
            for lk in links
        ]
    }


@router.delete("/projects/{project_id}/review-links/{link_id}", status_code=204)
async def revoke_review_link(
    project_id: str,
    link_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await _get_project_or_404(project_id, current_user.id, db)
    link_uuid = _parse_uuid(link_id, "link_id")
    link = (
        await db.execute(
            select(ReviewLink).where(
                ReviewLink.id == link_uuid, ReviewLink.project_id == project.id
            )
        )
    ).scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=404, detail="Review link not found")
    await db.delete(link)
    await db.commit()


@router.get("/review/{token}")
async def get_public_review_portal(
    token: str,
    password: Optional[str] = Query(None),
    x_review_password: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db),
):
    link = await _validate_review_link(db, token, x_review_password or password)
    project = (
        await db.execute(select(Project).where(Project.id == link.project_id))
    ).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    latest_tl = (
        await db.execute(
            select(Timeline)
            .where(Timeline.project_id == project.id)
            .order_by(Timeline.version_number.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    comments = (
        await db.execute(
            select(ReviewComment)
            .where(ReviewComment.project_id == project.id)
            .order_by(ReviewComment.timestamp.asc())
        )
    ).scalars().all()

    return {
        "token": str(link.id),
        "project": {
            "id": str(project.id),
            "name": project.name,
            "platform": project.platform,
        },
        "timeline": {
            "id": str(latest_tl.id),
            "version_number": latest_tl.version_number,
            "total_duration": latest_tl.total_duration,
        }
        if latest_tl
        else None,
        "comments": [
            {
                "id": str(c.id),
                "text": c.text,
                "timestamp_seconds": c.timestamp or 0.0,
                "status": c.status.value,
                "created_at": c.created_at.isoformat(),
            }
            for c in comments
        ],
    }


@router.post("/review/{token}/feedback", status_code=201)
async def submit_public_review_feedback(
    token: str,
    body: PublicReviewFeedbackIn,
    x_review_password: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db),
):
    link = await _validate_review_link(db, token, x_review_password or body.password)
    comment = ReviewComment(
        project_id=link.project_id,
        user_id=None,
        text=body.text,
        timestamp=body.timestamp_seconds,
        status=body.decision or ReviewStatus.PENDING,
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)
    return {
        "id": str(comment.id),
        "project_id": str(comment.project_id),
        "text": comment.text,
        "timestamp_seconds": comment.timestamp or 0.0,
        "status": comment.status.value,
        "created_at": comment.created_at.isoformat(),
    }


# ── Timeline Locks & Presence Cursors (Phase 30) ─────────────────────────────

class CursorPositionIn(BaseModel):
    position_seconds: float = Field(0.0, ge=0.0)
    track_id: Optional[str] = None


async def _get_owned_timeline(
    db: AsyncSession, timeline_id: str, user_id: UUID
) -> Timeline:
    tl_uuid = _parse_uuid(timeline_id, "timeline_id")
    tl = (
        await db.execute(
            select(Timeline)
            .join(Project, Project.id == Timeline.project_id)
            .where(Timeline.id == tl_uuid, Project.user_id == user_id)
        )
    ).scalar_one_or_none()
    if not tl:
        raise HTTPException(status_code=404, detail="Timeline not found")
    return tl


@router.post("/timelines/{timeline_id}/lock")
async def acquire_timeline_lock(
    timeline_id: str,
    ttl_minutes: int = Query(15, ge=1, le=120),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tl = await _get_owned_timeline(db, timeline_id, current_user.id)
    now = datetime.now(UTC)
    existing = (
        await db.execute(select(ProjectLock).where(ProjectLock.timeline_id == tl.id))
    ).scalar_one_or_none()

    if existing:
        exp = existing.expires_at
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        is_expired = exp is not None and exp < now
        if existing.user_id != current_user.id and not is_expired:
            raise HTTPException(status_code=409, detail="Timeline locked by another user")
        existing.user_id = current_user.id
        existing.locked_at = now
        existing.expires_at = now + timedelta(minutes=ttl_minutes)
        lock = existing
    else:
        lock = ProjectLock(
            timeline_id=tl.id,
            user_id=current_user.id,
            locked_at=now,
            expires_at=now + timedelta(minutes=ttl_minutes),
        )
        db.add(lock)

    await db.commit()
    await db.refresh(lock)
    return {
        "timeline_id": str(lock.timeline_id),
        "locked_by": str(lock.user_id),
        "expires_at": lock.expires_at.isoformat() if lock.expires_at else None,
    }


@router.get("/timelines/{timeline_id}/lock")
async def get_timeline_lock(
    timeline_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tl = await _get_owned_timeline(db, timeline_id, current_user.id)
    lock = (
        await db.execute(select(ProjectLock).where(ProjectLock.timeline_id == tl.id))
    ).scalar_one_or_none()
    if not lock:
        return {"locked": False, "timeline_id": str(tl.id)}
    exp = lock.expires_at
    if exp is not None and exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    if exp is not None and exp < datetime.now(UTC):
        return {"locked": False, "timeline_id": str(tl.id)}
    return {
        "locked": True,
        "timeline_id": str(lock.timeline_id),
        "locked_by": str(lock.user_id),
        "expires_at": lock.expires_at.isoformat() if lock.expires_at else None,
    }


@router.delete("/timelines/{timeline_id}/lock", status_code=204)
async def release_timeline_lock(
    timeline_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tl = await _get_owned_timeline(db, timeline_id, current_user.id)
    lock = (
        await db.execute(
            select(ProjectLock).where(
                ProjectLock.timeline_id == tl.id,
                ProjectLock.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if lock:
        await db.delete(lock)
        await db.commit()


@router.post("/timelines/{timeline_id}/cursor")
async def update_collaborator_cursor(
    timeline_id: str,
    body: CursorPositionIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tl = await _get_owned_timeline(db, timeline_id, current_user.id)
    pos_json = json.dumps({"position_seconds": body.position_seconds, "track_id": body.track_id})
    cur = (
        await db.execute(
            select(CollaboratorCursor).where(
                CollaboratorCursor.timeline_id == tl.id,
                CollaboratorCursor.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if cur:
        cur.position = pos_json
        cur.last_updated = datetime.now(UTC)
    else:
        cur = CollaboratorCursor(
            timeline_id=tl.id,
            user_id=current_user.id,
            position=pos_json,
        )
        db.add(cur)
    await db.commit()
    return {"timeline_id": str(tl.id), "user_id": str(current_user.id), "position": body.model_dump()}


@router.get("/timelines/{timeline_id}/cursors")
async def list_collaborator_cursors(
    timeline_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tl = await _get_owned_timeline(db, timeline_id, current_user.id)
    rows = (
        await db.execute(
            select(CollaboratorCursor).where(CollaboratorCursor.timeline_id == tl.id)
        )
    ).scalars().all()
    cursors = []
    for r in rows:
        try:
            pos = json.loads(r.position)
        except Exception:
            pos = {"position_seconds": 0.0}
        cursors.append(
            {
                "user_id": str(r.user_id),
                "position": pos,
                "last_updated": r.last_updated.isoformat() if r.last_updated else None,
            }
        )
    return {
        "timeline_id": str(tl.id),
        "cursors": cursors,
        "online_peers": hub.peer_count(str(tl.project_id)),
    }


class CollaborationHub:
    """In-memory WebSocket broadcast hub partitioned by project_id."""

    def __init__(self) -> None:
        self._rooms: Dict[str, Set[WebSocket]] = defaultdict(set)

    async def connect(self, project_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._rooms[project_id].add(ws)
        await self.broadcast(
            project_id,
            {"type": "presence", "online_peers": len(self._rooms[project_id])},
        )

    def disconnect(self, project_id: str, ws: WebSocket) -> None:
        room = self._rooms.get(project_id)
        if room and ws in room:
            room.discard(ws)
            if not room:
                self._rooms.pop(project_id, None)

    def peer_count(self, project_id: str) -> int:
        return len(self._rooms.get(project_id, ()))

    async def broadcast(self, project_id: str, payload: dict) -> None:
        dead: list[WebSocket] = []
        for peer in list(self._rooms.get(project_id, ())):
            try:
                await peer.send_json(payload)
            except Exception:
                dead.append(peer)
        for ws in dead:
            self.disconnect(project_id, ws)


hub = CollaborationHub()


@router.websocket("/ws/projects/{project_id}")
async def project_collaboration_ws(
    websocket: WebSocket,
    project_id: str,
    token: Optional[str] = Query(None),
):
    """Authenticated real-time collaboration channel for cursors, locks, and comments."""
    raw_token = token or websocket.cookies.get("access_token")
    subject = decode_access_token(raw_token) if raw_token else None
    if not subject:
        await websocket.close(code=4401)
        return

    try:
        user_uuid = UUID(str(subject))
        proj_uuid = UUID(str(project_id))
    except (TypeError, ValueError):
        await websocket.close(code=4400)
        return

    async with database.async_session_maker() as db:
        proj = (
            await db.execute(
                select(Project).where(Project.id == proj_uuid, Project.user_id == user_uuid)
            )
        ).scalar_one_or_none()
        if not proj:
            await websocket.close(code=4404)
            return

    pid_str = str(proj_uuid)
    await hub.connect(pid_str, websocket)
    try:
        while True:
            msg = await websocket.receive_json()
            if isinstance(msg, dict):
                event = {
                    **msg,
                    "user_id": str(user_uuid),
                    "project_id": pid_str,
                    "online_peers": hub.peer_count(pid_str),
                }
                await hub.broadcast(pid_str, event)
    except WebSocketDisconnect:
        hub.disconnect(pid_str, websocket)
        await hub.broadcast(
            pid_str, {"type": "presence", "online_peers": hub.peer_count(pid_str)}
        )
    except Exception:
        hub.disconnect(pid_str, websocket)
