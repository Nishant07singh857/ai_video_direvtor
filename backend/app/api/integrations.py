"""External-integration status: one honest, secret-free availability report.

GET /integrations/status (authenticated) -> per-integration
``status`` in {available, disabled, not_configured, unavailable,
not_supported} plus a plain-language detail and the setup doc section.
Booleans only: API keys, bucket credentials and Redis URLs/passwords are
never echoed.  "available" means configured + locally detectable; it does
NOT prove a live external call succeeds (provider quality, bucket
permissions, GPU under load) -- docs/INTEGRATIONS.md says how to verify
each one live.  Nothing here fabricates success for a missing system.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
from typing import Any, Dict

from fastapi import APIRouter, Depends

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.models import User
from app.services.auto_editor_service import blender_status

router = APIRouter()

DOC = "docs/INTEGRATIONS.md"


def _entry(status: str, detail: str, anchor: str, **extra: Any) -> Dict[str, Any]:
    return {"status": status, "detail": detail,
            "setup": f"{DOC}#{anchor}", **extra}


def _module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def build_integrations_status(gpu: Dict[str, Any]) -> Dict[str, Any]:
    """Pure-ish assembly from current settings; gpu probe passed in."""
    llm_configured = bool(settings.LLM_API_URL and settings.LLM_MODEL)
    if not settings.LLM_ENABLED:
        llm = _entry("disabled",
                     "LLM off hai; deterministic parser/heuristic chal raha "
                     "hai. LLM planner ke liye LLM_ENABLED=true + provider "
                     "chahiye.", "llm-provider", configured=llm_configured)
    elif not llm_configured:
        llm = _entry("not_configured",
                     "LLM_ENABLED=true par LLM_API_URL/LLM_MODEL adhoora "
                     "hai; LLM routes honest 501 denge.", "llm-provider",
                     configured=False)
    else:
        llm = _entry("available",
                     "LLM configured hai. Provider ki asal quality/availability "
                     "sirf live call se prove hogi.", "llm-provider",
                     configured=True, model=settings.LLM_MODEL)

    # Perception availability comes from the same status the perception
    # API reports (ONNX light route first) -- not ultralytics-only.
    from app.services.perception_service import perception_status

    perc = perception_status()
    if not settings.PERCEPTION_ENABLED:
        perception = _entry(
            "disabled",
            "Perception off hai; storyline footage-content se grounded "
            "nahi hai. PERCEPTION_ENABLED=true karo.",
            "perception-yolo--ocr--whisper",
            deps_installed=bool(perc["yolo"]["available"]))
    elif perc["effective_available"]:
        route = ("ONNX YOLO" if perc["yolo"]["onnx_model_path"]
                 else "ultralytics" if perc["yolo"]["ultralytics_installed"]
                 else "OCR")
        perception = _entry(
            "available",
            f"Perception route ready ({route}). COCO classes generic hain "
            "(person/vehicle/teddy bear), named character nahi pehchante. "
            "Run synchronous, frame cap lagu.",
            "perception-yolo--ocr--whisper", deps_installed=True,
            max_frames=settings.PERCEPTION_MAX_FRAMES,
            yolo=perc["yolo"], ocr=perc["ocr"])
    else:
        perception = _entry(
            "unavailable",
            "Perception on hai par koi route ready nahi: "
            "pip install -r backend/requirements-perception.txt && "
            "python scripts/download_perception_model.py (pinned YOLO "
            "ONNX, sha256-verified). Tab tak run honest skip/501 dega.",
            "perception-yolo--ocr--whisper", deps_installed=False,
            yolo=perc["yolo"], ocr=perc["ocr"], notes=perc["notes"])

    if not settings.TRANSCRIPTION_ENABLED:
        transcription = _entry(
            "disabled",
            "Transcription off hai; captions ke liye: python "
            "scripts/download_whisper_model.py phir printed env "
            "(TRANSCRIPTION_ENABLED=true + model dir) set karke restart.",
            "perception-yolo--ocr--whisper",
            deps_installed=_module("faster_whisper"),
            model_size=settings.TRANSCRIPTION_MODEL_SIZE)
    elif not _module("faster_whisper"):
        transcription = _entry(
            "unavailable",
            "TRANSCRIPTION_ENABLED=true par faster-whisper installed nahi; "
            "endpoints honest 501 denge.",
            "perception-yolo--ocr--whisper", deps_installed=False)
    else:
        transcription = _entry(
            "available",
            "faster-whisper installed; model "
            f"'{settings.TRANSCRIPTION_MODEL_SIZE}' use hoga (local dir "
            "ho to download nahi hoga).",
            "perception-yolo--ocr--whisper",
            deps_installed=True,
            model_size=settings.TRANSCRIPTION_MODEL_SIZE)

    if settings.STORAGE_PROVIDER == "s3":
        s3_ready = bool((settings.S3_BUCKET or os.getenv("AWS_S3_BUCKET"))
                        and (settings.S3_ACCESS_KEY
                             or os.getenv("AWS_ACCESS_KEY_ID"))
                        and (settings.S3_SECRET_KEY
                             or os.getenv("AWS_SECRET_ACCESS_KEY")))
        storage = _entry(
            "available" if s3_ready else "not_configured",
            "STORAGE_PROVIDER=s3. Bucket/credentials configured hain; asal "
            "permission sirf live bucket call se prove hogi."
            if s3_ready else
            "STORAGE_PROVIDER=s3 par bucket/credentials adhoore hain.",
            "s3-storage", provider="s3", configured=s3_ready)
    else:
        storage = _entry("available",
                         "Local disk storage (MEDIA_STORAGE_ROOT). S3 opt-in "
                         "hai, default nahi.", "s3-storage",
                         provider="local", configured=True)

    blender = blender_status()
    hw = gpu.get("hardware_encoders") or {}
    usable = sorted(k for k, v in hw.items() if v)
    return {
        "integrations": {
            "llm": llm,
            "perception": perception,
            "transcription": transcription,
            "storage": storage,
            "gpu_encoding": _entry(
                "available" if usable else "unavailable",
                ("Hardware encoder 1-frame probe pass: " + ", ".join(usable))
                if usable else
                "Koi hardware encoder (NVENC/QSV/AMF/VideoToolbox) is "
                "machine par usable nahi; render CPU libx264 se hoga. "
                "GPU/driver is product ke bahar hai.",
                "gpu--nvenc-encoding", usable_encoders=usable,
                fallback_encoder="libx264"),
            "blender": _entry(
                "available" if blender["available"] else "unavailable",
                blender["note"], "blender-real-3d-scene-render",
                configured_via=blender["configured_via"]),
            "music": _entry(
                "available",
                "Music sirf user-uploaded audio file se lagta hai (ducked "
                "background track). Product music generate/library se nahi "
                "deta; file na ho to warning, fake music kabhi nahi.",
                "music", mode="user_upload_only", generated=False),
            "three_d_character_generation": _entry(
                "not_supported",
                "Asal 3D character/scene generation is product ke andar "
                "nahi hai — wo bahari video/3D model mangta hai. Yahan 3D "
                "effects (parallax/perspective/cube/3D text) + optional "
                "Blender scene render hai.",
                "3d-character-generation", generated=False),
            "redis_celery": _entry(
                "available" if settings.CELERY_ENABLED else "disabled",
                "Celery on: render/AI queues Redis broker par hain "
                "(liveness /health/redis + /health/celery se dekho)."
                if settings.CELERY_ENABLED else
                "Celery off: local sync render fallback mode "
                "(RENDER_SYNC_FALLBACK). Production me Redis + workers "
                "chahiye; REDIS_PASSWORD wala note docs me hai.",
                "redis--celery-production",
                celery_enabled=bool(settings.CELERY_ENABLED)),
        },
        "note": ("status=available ka matlab configured + locally "
                 "detectable hai; live external safalta ka saboot nahi. "
                 "Har integration ko live verify karne ka tareeka "
                 f"{DOC} me hai."),
    }


@router.get("/integrations/status")
async def integrations_status(
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    from app.api.rendering import _probe_ffmpeg_encoders
    gpu = await asyncio.to_thread(_probe_ffmpeg_encoders)
    return build_integrations_status(gpu)
