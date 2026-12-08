"""Media Management API (Phase 20): Nested bins, asset tags, and timecoded markers."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, get_owned_project
from app.models import Project, User
from app.services.media_management_service import MediaManagementService

router = APIRouter()
service = MediaManagementService()


class BinCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    parent_id: Optional[str] = None


class BinAssignAssetRequest(BaseModel):
    media_id: str


class TagCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)


class MarkerCreateRequest(BaseModel):
    timestamp: float = Field(..., ge=0.0)
    name: str = Field(..., min_length=1, max_length=255)
    color: Optional[str] = None


@router.get("/")
def get_media_management_info(current_user: User = Depends(get_current_user)):
    return service.get_info()


@router.get("/projects/{project_id}/overview")
async def get_project_media_overview(
    project_id: UUID,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_project_overview(db, project.id)


@router.get("/projects/{project_id}/bins")
async def list_bins(
    project_id: UUID,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    return {"bins": await service.list_bins(db, project.id)}


@router.post("/projects/{project_id}/bins", status_code=status.HTTP_201_CREATED)
async def create_bin(
    project_id: UUID,
    body: BinCreateRequest,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    return await service.create_bin(db, project.id, body.name, body.parent_id)


@router.delete("/projects/{project_id}/bins/{bin_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_bin(
    project_id: UUID,
    bin_id: str,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    await service.delete_bin(db, project.id, bin_id)


@router.post("/projects/{project_id}/bins/{bin_id}/assets")
async def add_asset_to_bin(
    project_id: UUID,
    bin_id: str,
    body: BinAssignAssetRequest,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    return await service.add_asset_to_bin(db, project.id, bin_id, body.media_id)


@router.delete(
    "/projects/{project_id}/bins/{bin_id}/assets/{media_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_asset_from_bin(
    project_id: UUID,
    bin_id: str,
    media_id: str,
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    await service.remove_asset_from_bin(db, project.id, bin_id, media_id)


@router.get("/assets/{media_id}/tags")
async def list_asset_tags(
    media_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await service.get_owned_asset(db, media_id, current_user.id)
    return {"media_id": str(asset.id), "tags": await service.list_tags(db, asset.id)}


@router.post("/assets/{media_id}/tags")
async def add_asset_tag(
    media_id: str,
    body: TagCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await service.get_owned_asset(db, media_id, current_user.id)
    tags = await service.add_tag(db, asset.id, body.name)
    return {"media_id": str(asset.id), "tags": tags}


@router.delete("/assets/{media_id}/tags/{tag_name}")
async def remove_asset_tag(
    media_id: str,
    tag_name: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await service.get_owned_asset(db, media_id, current_user.id)
    tags = await service.remove_tag(db, asset.id, tag_name)
    return {"media_id": str(asset.id), "tags": tags}


@router.get("/assets/{media_id}/markers")
async def list_asset_markers(
    media_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await service.get_owned_asset(db, media_id, current_user.id)
    return {"media_id": str(asset.id), "markers": await service.list_markers(db, asset.id)}


@router.post("/assets/{media_id}/markers", status_code=status.HTTP_201_CREATED)
async def add_asset_marker(
    media_id: str,
    body: MarkerCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await service.get_owned_asset(db, media_id, current_user.id)
    return await service.add_marker(
        db, asset.id, body.timestamp, body.name, body.color
    )


@router.delete(
    "/assets/{media_id}/markers/{marker_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_asset_marker(
    media_id: str,
    marker_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    asset = await service.get_owned_asset(db, media_id, current_user.id)
    await service.delete_marker(db, asset.id, marker_id)
