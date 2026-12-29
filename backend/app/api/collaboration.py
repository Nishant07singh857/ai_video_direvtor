"""Collaboration & Review Links API — Phase 30 & 31."""

from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Dict, Optional, Set
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import database
from app.core.database import get_db
from app.core.dependencies import (
    ROLE_RANK,
    get_current_user,
    require_project_role,
    resolve_project_role,
)
from app.core.security import (
    get_password_hash_async,
    is_jti_revoked,
    verify_password_async,
    verify_token,
)
from app.models import Project, User
from app.models.collaboration import (
    CollaboratorCursor,
    Organization,
    OrganizationMember,
    ProjectCollaborator,
    ProjectLock,
    Team,
    WorkspaceRole,
)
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
    text: str = Field(..., min_length=1, max_length=5000)
    timestamp_seconds: float = Field(0.0, ge=0.0)
    x_coord: Optional[float] = None
    y_coord: Optional[float] = None

    @field_validator("text")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("text must not be blank")
        return stripped


class CommentStatusUpdate(BaseModel):
    status: ReviewStatus


class ReviewLinkCreate(BaseModel):
    password: Optional[str] = Field(None, min_length=1, max_length=128)
    expires_in_hours: Optional[int] = Field(168, ge=1, le=8760)


class PublicReviewFeedbackIn(BaseModel):
    # Optional so a client can Approve/Reject without typing feedback;
    # the endpoint still requires text OR a non-pending decision.
    text: str = Field(default="", max_length=2000)
    timestamp_seconds: float = Field(0.0, ge=0.0)
    decision: Optional[ReviewStatus] = None
    password: Optional[str] = None


async def _get_project_or_404(
    project_id: str,
    user_id: UUID,
    db: AsyncSession,
    min_role: str = "viewer",
) -> Project:
    proj_uuid = _parse_uuid(project_id, "project_id")
    project, _ = await require_project_role(proj_uuid, user_id, db, min_role=min_role)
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
        # bcrypt verify off the event loop (threadpool version).
        if not password or not await verify_password_async(password, link.password_hash):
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
    project = await _get_project_or_404(project_id, current_user.id, db, min_role="reviewer")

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
    project = await _get_project_or_404(project_id, current_user.id, db, min_role="reviewer")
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
    project = await _get_project_or_404(project_id, current_user.id, db, min_role="reviewer")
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
    _, actor_role = await resolve_project_role(project.id, current_user.id, db)
    if comment.user_id != current_user.id and ROLE_RANK.get(actor_role or "", 0) < ROLE_RANK["admin"]:
        raise HTTPException(status_code=403, detail="Only comment authors or project admins may delete comments")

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
    project = await _get_project_or_404(project_id, current_user.id, db, min_role="admin")
    # bcrypt hash off the event loop (threadpool version).
    pwd_hash = await get_password_hash_async(body.password) if body.password else None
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
    # Tokens are bearer credentials: listing them needs admin, not viewer.
    project = await _get_project_or_404(project_id, current_user.id, db, min_role="admin")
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
    project = await _get_project_or_404(project_id, current_user.id, db, min_role="admin")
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


def _sign_review_video(link_id: str, job_id: str, expires: int) -> str:
    import hashlib
    import hmac as _hmac

    from app.core.config import settings
    msg = f"review-video:{link_id}:{job_id}:{expires}".encode()
    return _hmac.new(settings.SECRET_KEY.encode(), msg, hashlib.sha256).hexdigest()


async def _latest_completed_render(db: AsyncSession, project_id):
    from app.models.rendering import RenderJob, RenderJobStatus
    return (
        await db.execute(
            select(RenderJob)
            .where(RenderJob.project_id == project_id,
                   RenderJob.status == RenderJobStatus.COMPLETED,
                   RenderJob.output_storage_key.isnot(None))
            .order_by(RenderJob.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


@router.get("/review/{token}")
async def get_public_review_portal(
    token: str,
    # Header only: a ?password= query value lands in logs/history (M-10).
    x_review_password: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db),
):
    link = await _validate_review_link(db, token, x_review_password)
    project = (
        await db.execute(select(Project).where(Project.id == link.project_id))
    ).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    latest_tl = (
        await db.execute(
            select(Timeline)
            .where(Timeline.project_id == project.id)
            .order_by(Timeline.created_at.desc())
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

    # Signed stream of the latest completed render (issued only after
    # the portal password check above; None = honest "no preview yet").
    from app.core.config import settings as _settings
    render_job = await _latest_completed_render(db, project.id)
    video = None
    if render_job is not None:
        import time as _time
        expires = int(_time.time()) + 3600
        sig = _sign_review_video(str(link.id), str(render_job.id), expires)
        video = {
            "render_job_id": str(render_job.id),
            "timeline_id": str(render_job.timeline_id) if render_job.timeline_id else None,
            "duration_seconds": render_job.duration,
            "stream_path": (
                f"{_settings.API_V1_PREFIX}/collaboration/review/{link.id}/video"
                f"?expires={expires}&sig={sig}"
            ),
        }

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
        "video": video,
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
    text = (body.text or "").strip()
    if not text and (body.decision is None or body.decision == ReviewStatus.PENDING):
        raise HTTPException(
            status_code=422,
            detail="Feedback text or an approve/reject decision is required")
    if not text:
        # decision is non-pending here (checked above)
        assert body.decision is not None
        text = {"approved": "Approved", "rejected": "Rejected",
                "needs_revision": "Needs revision"}.get(body.decision.value, "Decision")
    comment = ReviewComment(
        project_id=link.project_id,
        user_id=None,
        text=text,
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


@router.get("/review/{token}/video")
async def stream_public_review_video(
    token: str,
    expires: int = Query(...),
    sig: str = Query(...),
    db: AsyncSession = Depends(get_db),
):
    """Stream the latest completed render to the review portal.

    The signed URL is only issued by the (password-gated) portal GET;
    here we re-check link validity (revoked/expired links stop working)
    and the HMAC signature, so no password travels in the video URL.
    """
    import hmac as _hmac
    import os
    import time as _time

    from fastapi.responses import FileResponse

    if int(_time.time()) > expires:
        raise HTTPException(status_code=403, detail="Review video link has expired")
    # Link must still exist and be unexpired (password already checked
    # when the signed URL was issued).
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
    render_job = await _latest_completed_render(db, link.project_id)
    if render_job is None:
        raise HTTPException(status_code=404, detail="No completed render for this project yet")
    expected = _sign_review_video(str(link.id), str(render_job.id), expires)
    if not _hmac.compare_digest(expected, sig):
        raise HTTPException(status_code=403, detail="Invalid review video signature")
    from app.services.storage import get_storage_service
    file_path = get_storage_service().get_path(render_job.output_storage_key)
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Render file not found on disk")
    return FileResponse(file_path, media_type="video/mp4",
                        headers={"Accept-Ranges": "bytes"})


# ── Timeline Locks & Presence Cursors (Phase 30) ─────────────────────────────

class CursorPositionIn(BaseModel):
    position_seconds: float = Field(0.0, ge=0.0)
    track_id: Optional[str] = None


async def _get_owned_timeline(
    db: AsyncSession,
    timeline_id: str,
    user_id: UUID,
    min_role: str = "editor",
) -> Timeline:
    tl_uuid = _parse_uuid(timeline_id, "timeline_id")
    tl = (await db.execute(select(Timeline).where(Timeline.id == tl_uuid))).scalar_one_or_none()
    if not tl:
        raise HTTPException(status_code=404, detail="Timeline not found")
    await require_project_role(tl.project_id, user_id, db, min_role=min_role)
    return tl


@router.post("/timelines/{timeline_id}/lock")
async def acquire_timeline_lock(
    timeline_id: str,
    ttl_minutes: int = Query(15, ge=1, le=120),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tl = await _get_owned_timeline(db, timeline_id, current_user.id, min_role="editor")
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
    tl = await _get_owned_timeline(db, timeline_id, current_user.id, min_role="viewer")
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
    tl = await _get_owned_timeline(db, timeline_id, current_user.id, min_role="editor")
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
    tl = await _get_owned_timeline(db, timeline_id, current_user.id, min_role="editor")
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
    tl = await _get_owned_timeline(db, timeline_id, current_user.id, min_role="viewer")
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


# Client->server event types a peer may broadcast. Anything else (incl.
# spoofed server events like "presence") is dropped, not relayed.
_WS_CLIENT_EVENT_TYPES = {"cursor", "lock", "comment", "typing", "ping"}
# Edit-ish events need editor+; viewers/reviewers may only ping.
_WS_EDITOR_EVENT_TYPES = {"cursor", "lock", "comment", "typing"}
_WS_MAX_MESSAGE_BYTES = 16 * 1024
_WS_MAX_MESSAGES_PER_MINUTE = 240


@router.websocket("/ws/projects/{project_id}")
async def project_collaboration_ws(
    websocket: WebSocket,
    project_id: str,
):
    """Authenticated collaboration channel (cursors, locks, comments).

    Auth is cookie or Authorization header ONLY -- never ?token= (query
    strings leak into logs/history). Validation matches get_current_user:
    signature/expiry, JTI denylist (logout), token_version (password
    change/reset), active user, project membership. A revoked token
    that HTTP rejects must not connect here either (H-1).
    """
    auth_header = websocket.headers.get("authorization") or ""
    raw_token = (
        auth_header.split(" ", 1)[1].strip()
        if auth_header.lower().startswith("bearer ")
        else websocket.cookies.get("access_token")
    )
    payload = verify_token(raw_token) if raw_token else None
    if not payload or not payload.get("sub"):
        await websocket.close(code=4401)
        return
    if await is_jti_revoked(payload.get("jti")):
        await websocket.close(code=4401)
        return
    try:
        user_uuid = UUID(str(payload["sub"]))
        proj_uuid = UUID(str(project_id))
    except (TypeError, ValueError):
        await websocket.close(code=4400)
        return

    async with database.async_session_maker() as db:
        user = (
            await db.execute(select(User).where(User.id == user_uuid))
        ).scalar_one_or_none()
        if user is None or not user.is_active:
            await websocket.close(code=4401)
            return
        if int(payload.get("tv") or 0) != int(user.token_version or 0):
            await websocket.close(code=4401)
            return
        proj, member_role = await resolve_project_role(proj_uuid, user_uuid, db)
        if not proj or not member_role:
            await websocket.close(code=4404)
            return

    pid_str = str(proj_uuid)
    await hub.connect(pid_str, websocket)
    window_start = time.monotonic()
    window_count = 0
    try:
        while True:
            raw = await websocket.receive_text()
            if len(raw.encode("utf-8")) > _WS_MAX_MESSAGE_BYTES:
                await websocket.close(code=4409)
                return
            now = time.monotonic()
            if now - window_start >= 60.0:
                window_start, window_count = now, 0
            window_count += 1
            if window_count > _WS_MAX_MESSAGES_PER_MINUTE:
                await websocket.close(code=4429)
                return
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            event_type = msg.get("type")
            if event_type not in _WS_CLIENT_EVENT_TYPES:
                continue
            if (
                event_type in _WS_EDITOR_EVENT_TYPES
                and ROLE_RANK.get(member_role, 0) < ROLE_RANK["editor"]
            ):
                continue
            event = {
                **msg,
                "user_id": str(user_uuid),
                "role": member_role,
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


# ── Organizations, Teams & Project ACLs (Phase 30) ───────────────────────────

class OrganizationCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    slug: Optional[str] = Field(None, min_length=2, max_length=120)


class TeamCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)


class MemberInviteIn(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    role: WorkspaceRole = WorkspaceRole.EDITOR


class MemberRoleUpdate(BaseModel):
    role: WorkspaceRole


def _slugify_org(name: str, explicit: Optional[str]) -> str:
    raw = (explicit or name).strip().lower()
    cleaned = "".join(ch if ch.isalnum() or ch == "-" else "-" for ch in raw)
    return "-".join(part for part in cleaned.split("-") if part) or "workspace"


async def _require_org_role(
    org_id: str, user_id: UUID, db: AsyncSession, min_role: str = "viewer"
) -> tuple[Organization, str]:
    oid = _parse_uuid(org_id, "organization_id")
    org = (await db.execute(select(Organization).where(Organization.id == oid))).scalar_one_or_none()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    if org.owner_id == user_id:
        return org, "owner"
    mem = (
        await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == oid,
                OrganizationMember.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if not mem:
        raise HTTPException(status_code=404, detail="Organization not found")
    role = str(mem.role).lower()
    if ROLE_RANK.get(role, 0) < ROLE_RANK.get(min_role, 1):
        raise HTTPException(status_code=403, detail=f"Requires {min_role} organization role")
    return org, role


@router.post("/organizations", status_code=201)
async def create_organization(
    body: OrganizationCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    slug = _slugify_org(body.name, body.slug)
    existing = (await db.execute(select(Organization).where(Organization.slug == slug))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="Organization slug already exists")
    org = Organization(name=body.name.strip(), slug=slug, owner_id=current_user.id)
    db.add(org)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=current_user.id, role=WorkspaceRole.OWNER.value))
    await db.commit()
    await db.refresh(org)
    return {"id": str(org.id), "name": org.name, "slug": org.slug, "role": "owner"}


@router.get("/organizations")
async def list_organizations(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(Organization, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
            .where(OrganizationMember.user_id == current_user.id)
            .order_by(Organization.created_at.desc())
        )
    ).all()
    return {
        "organizations": [
            {"id": str(org.id), "name": org.name, "slug": org.slug, "role": role}
            for org, role in rows
        ]
    }


@router.post("/organizations/{org_id}/teams", status_code=201)
async def create_team(
    org_id: str,
    body: TeamCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    org, _ = await _require_org_role(org_id, current_user.id, db, min_role="admin")
    team = Team(organization_id=org.id, name=body.name.strip())
    db.add(team)
    await db.commit()
    await db.refresh(team)
    return {"id": str(team.id), "organization_id": str(org.id), "name": team.name}


@router.get("/organizations/{org_id}/teams")
async def list_teams(
    org_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    org, _ = await _require_org_role(org_id, current_user.id, db, min_role="viewer")
    teams = (
        await db.execute(select(Team).where(Team.organization_id == org.id).order_by(Team.created_at.asc()))
    ).scalars().all()
    return {"teams": [{"id": str(t.id), "name": t.name} for t in teams]}


@router.post("/organizations/{org_id}/members", status_code=201)
async def add_organization_member(
    org_id: str,
    body: MemberInviteIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    org, _ = await _require_org_role(org_id, current_user.id, db, min_role="admin")
    if body.role == WorkspaceRole.OWNER:
        raise HTTPException(status_code=400, detail="Cannot assign owner role via invite")
    target = (
        await db.execute(select(User).where(User.email == body.email.strip().lower()))
    ).scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    existing = (
        await db.execute(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == org.id,
                OrganizationMember.user_id == target.id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        existing.role = body.role.value
        mem = existing
    else:
        mem = OrganizationMember(organization_id=org.id, user_id=target.id, role=body.role.value)
        db.add(mem)
    await db.commit()
    return {"organization_id": str(org.id), "user_id": str(target.id), "email": target.email, "role": mem.role}


@router.get("/projects/{project_id}/permissions")
async def get_project_permissions(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj_uuid = _parse_uuid(project_id, "project_id")
    project, role = await require_project_role(proj_uuid, current_user.id, db, min_role="viewer")
    rank = ROLE_RANK.get(role, 0)
    return {
        "project_id": str(project.id),
        "user_id": str(current_user.id),
        "role": role,
        "can_view": rank >= ROLE_RANK["viewer"],
        "can_comment": rank >= ROLE_RANK["reviewer"],
        "can_edit": rank >= ROLE_RANK["editor"],
        "can_manage_members": rank >= ROLE_RANK["admin"],
        "is_owner": role == "owner",
    }


@router.get("/projects/{project_id}/members")
async def list_project_members(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj_uuid = _parse_uuid(project_id, "project_id")
    project, _ = await require_project_role(proj_uuid, current_user.id, db, min_role="viewer")
    owner = (await db.execute(select(User).where(User.id == project.user_id))).scalar_one_or_none()
    members = []
    if owner:
        members.append({
            "user_id": str(owner.id),
            "email": owner.email,
            "full_name": owner.full_name,
            "role": WorkspaceRole.OWNER.value,
        })
    rows = (
        await db.execute(
            select(ProjectCollaborator, User)
            .join(User, User.id == ProjectCollaborator.user_id)
            .where(ProjectCollaborator.project_id == project.id)
            .order_by(ProjectCollaborator.created_at.asc())
        )
    ).all()
    for collab, usr in rows:
        members.append({
            "user_id": str(usr.id),
            "email": usr.email,
            "full_name": usr.full_name,
            "role": collab.role,
        })
    return {"project_id": str(project.id), "members": members}


@router.post("/projects/{project_id}/members", status_code=201)
async def invite_project_member(
    project_id: str,
    body: MemberInviteIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj_uuid = _parse_uuid(project_id, "project_id")
    project, _ = await require_project_role(proj_uuid, current_user.id, db, min_role="admin")
    if body.role == WorkspaceRole.OWNER:
        raise HTTPException(status_code=400, detail="Cannot invite additional project owner")
    target = (
        await db.execute(select(User).where(User.email == body.email.strip().lower()))
    ).scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == project.user_id:
        raise HTTPException(status_code=400, detail="User is already the project owner")

    existing = (
        await db.execute(
            select(ProjectCollaborator).where(
                ProjectCollaborator.project_id == project.id,
                ProjectCollaborator.user_id == target.id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        existing.role = body.role.value
        collab = existing
    else:
        collab = ProjectCollaborator(
            project_id=project.id,
            user_id=target.id,
            role=body.role.value,
            invited_by=current_user.id,
        )
        db.add(collab)
    await db.commit()
    return {
        "project_id": str(project.id),
        "user_id": str(target.id),
        "email": target.email,
        "full_name": target.full_name,
        "role": collab.role,
    }


@router.patch("/projects/{project_id}/members/{member_user_id}")
async def update_project_member_role(
    project_id: str,
    member_user_id: str,
    body: MemberRoleUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj_uuid = _parse_uuid(project_id, "project_id")
    project, _ = await require_project_role(proj_uuid, current_user.id, db, min_role="admin")
    target_uuid = _parse_uuid(member_user_id, "member_user_id")
    if target_uuid == project.user_id or body.role == WorkspaceRole.OWNER:
        raise HTTPException(status_code=400, detail="Cannot modify owner role")
    collab = (
        await db.execute(
            select(ProjectCollaborator).where(
                ProjectCollaborator.project_id == project.id,
                ProjectCollaborator.user_id == target_uuid,
            )
        )
    ).scalar_one_or_none()
    if not collab:
        raise HTTPException(status_code=404, detail="Collaborator not found")
    collab.role = body.role.value
    await db.commit()
    return {"project_id": str(project.id), "user_id": str(target_uuid), "role": collab.role}


@router.delete("/projects/{project_id}/members/{member_user_id}", status_code=204)
async def remove_project_member(
    project_id: str,
    member_user_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj_uuid = _parse_uuid(project_id, "project_id")
    project, _ = await require_project_role(proj_uuid, current_user.id, db, min_role="admin")
    target_uuid = _parse_uuid(member_user_id, "member_user_id")
    if target_uuid == project.user_id:
        raise HTTPException(status_code=400, detail="Cannot remove project owner")
    collab = (
        await db.execute(
            select(ProjectCollaborator).where(
                ProjectCollaborator.project_id == project.id,
                ProjectCollaborator.user_id == target_uuid,
            )
        )
    ).scalar_one_or_none()
    if collab:
        await db.delete(collab)
        await db.commit()
