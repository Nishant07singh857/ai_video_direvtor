from __future__ import annotations
from typing import Optional, List, Dict
from fastapi import APIRouter, Depends, Body
from pydantic import BaseModel, Field
try:
    from app.core.security import get_current_user
except ImportError:
    from app.core.dependencies import get_current_user
from app.models.user import User
from app.services.color_wheels_service import get_color_wheels_service

router = APIRouter()


class WheelValues(BaseModel):
    r: float = Field(0.0, ge=-1.0, le=1.0)
    g: float = Field(0.0, ge=-1.0, le=1.0)
    b: float = Field(0.0, ge=-1.0, le=1.0)


class FullGradeRequest(BaseModel):
    lift: Optional[WheelValues] = None
    gamma: Optional[WheelValues] = None
    gain: Optional[WheelValues] = None
    exposure: float = Field(0.0, ge=-5.0, le=5.0)
    contrast: float = Field(1.0, ge=0.1, le=3.0)
    saturation: float = Field(1.0, ge=0.0, le=3.0)


class CurvesRequest(BaseModel):
    master: Optional[List[List[float]]] = None
    red: Optional[List[List[float]]] = None
    green: Optional[List[List[float]]] = None
    blue: Optional[List[List[float]]] = None


class HSLRequest(BaseModel):
    hue_shift: float = Field(0.0, ge=-180.0, le=180.0)
    saturation: float = Field(1.0, ge=0.0, le=3.0)
    lightness: float = Field(0.0, ge=-1.0, le=1.0)


@router.post('/full-grade')
async def build_full_grade(
    body: FullGradeRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_color_wheels_service()
    filt = svc.build_full_grade_filter(
        lift=body.lift.model_dump() if body.lift else None,
        gamma=body.gamma.model_dump() if body.gamma else None,
        gain=body.gain.model_dump() if body.gain else None,
        exposure=body.exposure,
        contrast=body.contrast,
        saturation=body.saturation,
    )
    return {'ffmpeg_filter': filt, 'grade': body.model_dump()}


@router.post('/colorbalance')
async def build_colorbalance(
    lift: Optional[WheelValues] = None,
    gamma: Optional[WheelValues] = None,
    gain: Optional[WheelValues] = None,
    current_user: User = Depends(get_current_user),
):
    svc = get_color_wheels_service()
    l = lift.model_dump() if lift else {}
    gm = gamma.model_dump() if gamma else {}
    g = gain.model_dump() if gain else {}
    filt = svc.build_colorbalance_filter(
        l.get('r', 0), l.get('g', 0), l.get('b', 0),
        gm.get('r', 0), gm.get('g', 0), gm.get('b', 0),
        g.get('r', 0), g.get('g', 0), g.get('b', 0),
    )
    return {'ffmpeg_filter': filt}


@router.post('/curves')
async def build_curves(
    body: CurvesRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_color_wheels_service()
    filt = svc.build_curves_filter(body.master, body.red, body.green, body.blue)
    return {'ffmpeg_filter': filt}


@router.post('/hsl')
async def build_hsl(
    body: HSLRequest = Body(...),
    current_user: User = Depends(get_current_user),
):
    svc = get_color_wheels_service()
    filt = svc.build_hsl_filter(body.hue_shift, body.saturation, body.lightness)
    return {'ffmpeg_filter': filt}
