from fastapi import APIRouter, Depends, HTTPException, Body, Query
from pydantic import BaseModel, Field
from typing import Optional, List
from app.core.dependencies import get_current_user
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
    title: Optional[str] = None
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
):
    svc = get_content_calendar_service()
    entries = svc.list_entries(project_id, platform, status)
    return {'entries': [e.to_dict() for e in entries]}

@router.post('/entries')
async def create_entry(body: CreateEntryRequest = Body(...), current_user: User = Depends(get_current_user)):
    svc = get_content_calendar_service()
    entry = svc.create_entry(body.project_id, body.title, body.platform, body.scheduled_date, body.description, body.tags)
    return entry.to_dict()

@router.get('/entries/{entry_id}')
async def get_entry(entry_id: str, current_user: User = Depends(get_current_user)):
    svc = get_content_calendar_service()
    entry = svc.get_entry(entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail='Entry not found')
    return entry.to_dict()

@router.patch('/entries/{entry_id}')
async def update_entry(entry_id: str, body: UpdateEntryRequest = Body(...), current_user: User = Depends(get_current_user)):
    svc = get_content_calendar_service()
    entry = svc.update_entry(entry_id, **body.model_dump(exclude_none=True))
    if not entry:
        raise HTTPException(status_code=404, detail='Entry not found')
    return entry.to_dict()

@router.delete('/entries/{entry_id}')
async def delete_entry(entry_id: str, current_user: User = Depends(get_current_user)):
    svc = get_content_calendar_service()
    if not svc.delete_entry(entry_id):
        raise HTTPException(status_code=404, detail='Entry not found')
    return {'status': 'deleted', 'id': entry_id}

@router.get('/upcoming')
async def get_upcoming(days: int = Query(7, ge=1, le=90), current_user: User = Depends(get_current_user)):
    svc = get_content_calendar_service()
    entries = svc.get_upcoming(days)
    return {'entries': [e.to_dict() for e in entries], 'days': days}

@router.get('/platforms')
async def list_platforms(current_user: User = Depends(get_current_user)):
    svc = get_content_calendar_service()
    return {'platforms': svc.get_platforms()}
