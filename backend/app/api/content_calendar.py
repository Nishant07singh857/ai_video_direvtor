from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.project import Project
from app.models.user import User
from app.services.content_calendar_service import get_content_calendar_service

router = APIRouter()

class CreateEntryRequest(BaseModel):
    project_id: str
    title: str = Field(..., min_length=1, max_length=200)
    platform: str = Field('youtube')
    scheduled_date: str = Field(..., description='ISO date: 2024-12-25T10:00:00')
    description: str = Field('')
    tags: List[str] = Field(default_factory=list)

class UpdateEntryRequest(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    platform: Optional[str] = None
    scheduled_date: Optional[str] = None
    status: Optional[str] = None
    description: Optional[str] = None
    tags: Optional[List[str]] = None

@router.get('/entries')
async def list_entries(
    project_id: Optional[str] = Query(None),
    platform: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = get_content_calendar_service()
    entries = await svc.list_entries(db, project_id, platform, status, owner_id=str(current_user.id))
    return {'entries': [e.to_dict() for e in entries]}

@router.post('/entries')
async def create_entry(
    body: CreateEntryRequest = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Entry must belong to a project the caller owns.
    try:
        proj_uuid = UUID(str(body.project_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail='Invalid project_id UUID') from exc
    proj = (await db.execute(
        select(Project).where(Project.id == proj_uuid, Project.user_id == current_user.id)
    )).scalar_one_or_none()
    if not proj:
        raise HTTPException(status_code=404, detail='Project not found')
    svc = get_content_calendar_service()
    try:
        entry = await svc.create_entry(db, body.project_id, body.title, body.platform,
                                 body.scheduled_date, body.description, body.tags,
                                 owner_id=str(current_user.id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return entry.to_dict()

@router.get('/entries/{entry_id}')
async def get_entry(entry_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    svc = get_content_calendar_service()
    entry = await svc.get_entry(db, entry_id, owner_id=str(current_user.id))
    if not entry:
        raise HTTPException(status_code=404, detail='Entry not found')
    return entry.to_dict()

@router.patch('/entries/{entry_id}')
async def update_entry(entry_id: str, body: UpdateEntryRequest = Body(...), current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    svc = get_content_calendar_service()
    try:
        entry = await svc.update_entry(db, entry_id, owner_id=str(current_user.id),
                                 **body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not entry:
        raise HTTPException(status_code=404, detail='Entry not found')
    return entry.to_dict()

@router.delete('/entries/{entry_id}')
async def delete_entry(entry_id: str, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    svc = get_content_calendar_service()
    if not await svc.delete_entry(db, entry_id, owner_id=str(current_user.id)):
        raise HTTPException(status_code=404, detail='Entry not found')
    return {'status': 'deleted', 'id': entry_id}

@router.get('/upcoming')
async def get_upcoming(days: int = Query(7, ge=1, le=90), current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    svc = get_content_calendar_service()
    entries = await svc.get_upcoming(db, days, owner_id=str(current_user.id))
    return {'entries': [e.to_dict() for e in entries], 'days': days}

@router.get('/platforms')
async def list_platforms(current_user: User = Depends(get_current_user)):
    svc = get_content_calendar_service()
    return {'platforms': svc.get_platforms()}
