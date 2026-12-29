from fastapi import APIRouter, Depends, HTTPException, Body
from pydantic import BaseModel, Field
from typing import Optional
from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.title_card_service import get_title_card_service

router = APIRouter()

class TitleCardRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)
    style: str = Field('minimal', description='One of: minimal, cinematic, bold, lower_third, end_screen, subtitle_banner')
    width: int = Field(1920, ge=320, le=3840)
    height: int = Field(1080, ge=240, le=2160)
    duration: float = Field(5.0, ge=1, le=30)

class DrawtextRequest(BaseModel):
    text: str = Field(..., min_length=1)
    style: str = Field('minimal')
    x: str = Field('(w-text_w)/2')
    y: str = Field('(h-text_h)/2')
    start_time: float = Field(0, ge=0)
    duration: float = Field(5.0, ge=0.1)
    fade_in: float = Field(0.5, ge=0)
    fade_out: float = Field(0.5, ge=0)

@router.get('/styles')
async def list_styles(current_user: User = Depends(get_current_user)):
    svc = get_title_card_service()
    return {'styles': svc.list_styles()}

@router.post('/generate')
async def generate_title_card(body: TitleCardRequest = Body(...), current_user: User = Depends(get_current_user)):
    svc = get_title_card_service()
    try:
        path = await svc.generate_title_card(body.text, body.style, body.width, body.height, body.duration)
        from app.services.utility_download import with_download_url
        return with_download_url({'output_path': path, 'style': body.style, 'text': body.text})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post('/drawtext-filter')
async def get_drawtext_filter(body: DrawtextRequest = Body(...), current_user: User = Depends(get_current_user)):
    svc = get_title_card_service()
    try:
        filt = svc.build_drawtext_filter(body.text, body.style, body.x, body.y, body.start_time, body.duration, body.fade_in, body.fade_out)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {'filter': filt, 'style': body.style}
