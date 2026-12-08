"""AI Provider API (Phase 29): Capabilities, text generation, local vision/audio inspection."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.dependencies import get_current_user
from app.models import User
from app.services.ai_provider import ConfiguredAIProvider

router = APIRouter()
provider = ConfiguredAIProvider()


class TextPrompt(BaseModel):
    prompt: str


class VisionPrompt(BaseModel):
    image_url: str
    prompt: str


class AudioPrompt(BaseModel):
    audio_url: str


@router.get("/status")
async def get_provider_status(current_user: User = Depends(get_current_user)):
    return provider.get_capabilities()


@router.post("/generate_text")
async def generate_text(
    req: TextPrompt,
    current_user: User = Depends(get_current_user),
):
    try:
        res = await provider.generate_text(req.prompt)
        return {"result": res}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/analyze_vision")
async def analyze_vision(
    req: VisionPrompt,
    current_user: User = Depends(get_current_user),
):
    res = await provider.analyze_vision(req.image_url, req.prompt)
    return {"result": res}


@router.post("/process_audio")
async def process_audio(
    req: AudioPrompt,
    current_user: User = Depends(get_current_user),
):
    return await provider.process_audio(req.audio_url)
