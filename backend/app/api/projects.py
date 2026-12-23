from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import db_error_http_exception, get_db
from app.core.dependencies import get_current_user, get_owned_project
from app.models import User, Project
from app.schemas import ProjectCreate, ProjectResponse, ProjectUpdate, ProjectListResponse

router = APIRouter()

# Backwards-compatible dependency alias imported by sibling routers.
get_project = get_owned_project


# Project routes
@router.post("/projects", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    project_data: ProjectCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    project = Project(
        user_id=current_user.id,
        name=project_data.name,
        description=project_data.description,
        platform=project_data.platform,
    )
    db.add(project)
    try:
        await db.commit()
        await db.refresh(project)
    except Exception as e:
        await db.rollback()
        raise db_error_http_exception(e, "project write") from e
    return project


@router.get("/projects", response_model=ProjectListResponse)
async def list_projects(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Count total
    count_result = await db.execute(
        select(func.count(Project.id)).where(Project.user_id == current_user.id)
    )
    total = count_result.scalar_one()

    # Get projects
    offset = (page - 1) * page_size
    result = await db.execute(
        select(Project)
        .where(Project.user_id == current_user.id)
        .order_by(Project.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    projects = result.scalars().all()

    return {
        "projects": projects,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/projects/{project_id}", response_model=ProjectResponse)
async def get_project_detail(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.user_id == current_user.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return project


@router.patch("/projects/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: UUID,
    project_data: ProjectUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.user_id == current_user.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )

    update_data = project_data.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(project, field, value)

    try:
        await db.commit()
        await db.refresh(project)
    except Exception as e:
        await db.rollback()
        raise db_error_http_exception(e, "project write") from e
    return project


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.user_id == current_user.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )

    try:
        await db.delete(project)
        await db.commit()
    except Exception as e:
        await db.rollback()
        raise db_error_http_exception(e, "project write") from e


# ── Project Version Endpoints (Phase 21) ──────────────────────────────────────

import datetime, json as _json
import uuid as _uuid_module
from pydantic import BaseModel as _BaseModel
from typing import Optional as _Optional
from sqlalchemy import select as _select

class VersionCreateRequest(_BaseModel):
    user_instruction: _Optional[str] = None
    ai_decision: _Optional[str] = None
    label: _Optional[str] = None
    timeline_id: _Optional[str] = None


from app.services.version_store import pack_project_versions, unpack_project_versions


def _get_versions_from_project(project: "Project") -> list:
    """Versions are stored as JSON in project.description preserving plain description."""
    _, versions = unpack_project_versions(project.description)
    return versions


def _save_versions_to_project(project: "Project", versions: list) -> None:
    plain_desc, _ = unpack_project_versions(project.description)
    project.description = pack_project_versions(plain_desc, versions)


@router.post("/projects/{project_id}/versions")
async def create_project_version(
    project_id: str,
    body: VersionCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Snapshot the current timeline JSON as a new numbered version."""
    try:
        pid = _uuid_module.UUID(project_id)
        uid = current_user.id if isinstance(current_user.id, _uuid_module.UUID) else _uuid_module.UUID(str(current_user.id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid project_id UUID")

    result = await db.execute(
        _select(Project).where(Project.id == pid, Project.user_id == uid)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    versions = _get_versions_from_project(project)
    version_number = len(versions) + 1
    label_val = body.label or body.user_instruction
    timeline_snapshot_json = None
    if body.timeline_id:
        try:
            tid = _uuid_module.UUID(str(body.timeline_id))
            from app.models.phase4 import Timeline as _Timeline
            tl_res = await db.execute(_select(_Timeline).where(_Timeline.id == tid, _Timeline.project_id == pid))
            tl = tl_res.scalar_one_or_none()
            if tl and tl.timeline_json:
                timeline_snapshot_json = tl.timeline_json
        except ValueError:
            pass
    snapshot = {
        "version_id": str(_uuid_module.uuid4()),
        "version_number": version_number,
        "created_at": datetime.datetime.now(datetime.UTC).isoformat(),
        "label": label_val,
        "user_instruction": label_val,
        "ai_decision": body.ai_decision,
        "timeline_id": body.timeline_id,
        "timeline_snapshot_json": timeline_snapshot_json,
    }
    versions.append(snapshot)
    _save_versions_to_project(project, versions)
    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        raise db_error_http_exception(e, "create project version") from e
    return snapshot


@router.get("/projects/{project_id}/versions")
async def list_project_versions(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        pid = _uuid_module.UUID(project_id)
        uid = current_user.id if isinstance(current_user.id, _uuid_module.UUID) else _uuid_module.UUID(str(current_user.id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid project_id UUID")

    result = await db.execute(
        _select(Project).where(Project.id == pid, Project.user_id == uid)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    return _get_versions_from_project(project)


class VersionUpdateRequest(_BaseModel):
    label: str


@router.patch("/projects/{project_id}/versions/{version_id}")
async def update_project_version_label(
    project_id: str,
    version_id: str,
    body: VersionUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        pid = _uuid_module.UUID(project_id)
        uid = current_user.id if isinstance(current_user.id, _uuid_module.UUID) else _uuid_module.UUID(str(current_user.id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid project_id UUID")

    result = await db.execute(
        _select(Project).where(Project.id == pid, Project.user_id == uid)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    versions = _get_versions_from_project(project)
    updated_item = None
    cleaned_label = body.label.strip()
    if not cleaned_label:
        raise HTTPException(status_code=400, detail="Label cannot be empty")
    for v in versions:
        if v.get("version_id") == version_id:
            v["label"] = cleaned_label
            v["user_instruction"] = cleaned_label
            updated_item = v
            break
    if not updated_item:
        raise HTTPException(status_code=404, detail="Version not found")

    _save_versions_to_project(project, versions)
    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        raise db_error_http_exception(e, "update project version") from e
    return updated_item


@router.post("/projects/{project_id}/versions/{version_id}/restore")
async def restore_project_version(
    project_id: str,
    version_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        pid = _uuid_module.UUID(project_id)
        uid = current_user.id if isinstance(current_user.id, _uuid_module.UUID) else _uuid_module.UUID(str(current_user.id))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid project_id UUID")

    result = await db.execute(
        _select(Project).where(Project.id == pid, Project.user_id == uid)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    versions = _get_versions_from_project(project)
    target = next((v for v in versions if v["version_id"] == version_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Version not found")

    if target.get("timeline_id") and target.get("timeline_snapshot_json"):
        try:
            tid = _uuid_module.UUID(str(target["timeline_id"]))
            from app.models.phase4 import Timeline as _Timeline
            tl_res = await db.execute(_select(_Timeline).where(_Timeline.id == tid, _Timeline.project_id == pid))
            tl = tl_res.scalar_one_or_none()
            if tl:
                tl.timeline_json = target["timeline_snapshot_json"]
                tl.version_number = (tl.version_number or 0) + 1
                await db.commit()
        except ValueError:
            pass

    return {"restored": True, "version_number": target["version_number"]}

