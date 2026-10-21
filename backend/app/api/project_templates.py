from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
try:
    from app.core.security import get_current_user
except ImportError:
    from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.template_library import list_templates, get_template, apply_template_to_timeline

router = APIRouter()

class ApplyTemplateRequest(BaseModel):
    template_id: str
    project_name: Optional[str] = ''

@router.get('/list')
async def list_all_templates(current_user: User = Depends(get_current_user)):
    return {'templates': list_templates(), 'count': len(list_templates())}

@router.get('/{template_id}')
async def get_template_detail(
    template_id: str,
    current_user: User = Depends(get_current_user),
):
    tmpl = get_template(template_id)
    if not tmpl:
        raise HTTPException(status_code=404, detail=f'Template {template_id!r} not found')
    return {'id': template_id, **tmpl}

@router.post('/apply')
async def apply_template(
    body: ApplyTemplateRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    try:
        timeline_json = apply_template_to_timeline(body.template_id, body.project_name or '')
        return {'template_id': body.template_id, 'timeline_json': timeline_json}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
