from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from typing import List, Optional
try:
    from app.core.security import get_current_user
except ImportError:
    from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.batch_export_service import get_batch_export_service, PRESET_ARGS
import os, uuid

router = APIRouter()

AVAILABLE_PRESETS = list(PRESET_ARGS.keys())

class BatchExportRequest(BaseModel):
    input_path: str
    output_dir: Optional[str] = None
    presets: List[str] = Field(default_factory=lambda: ['youtube_1080p', 'instagram_reels'])
    base_name: str = 'export'

@router.get('/presets')
async def list_presets(current_user: User = Depends(get_current_user)):
    return {'presets': AVAILABLE_PRESETS}

@router.post('/start')
async def start_batch_export(
    body: BatchExportRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    if not os.path.exists(body.input_path):
        raise HTTPException(status_code=404, detail='Input file not found')
    # Validate presets
    invalid = [p for p in body.presets if p not in AVAILABLE_PRESETS]
    if invalid:
        raise HTTPException(status_code=400, detail=f'Unknown presets: {invalid}. Valid: {AVAILABLE_PRESETS}')
    
    output_dir = body.output_dir or f'/tmp/batch_export/{uuid.uuid4()}'
    svc = get_batch_export_service()
    results = await svc.batch_export(body.input_path, output_dir, body.presets, body.base_name)
    
    success_count = sum(1 for r in results if r['success'])
    return {
        'total': len(results),
        'succeeded': success_count,
        'failed': len(results) - success_count,
        'output_dir': output_dir,
        'results': results,
    }
