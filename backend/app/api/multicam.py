import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.multicam import MulticamAngle, MulticamSequence
from app.models.project import Project
from app.models.user import User
from app.services.multicam_service import multicam_service

router = APIRouter()


async def _get_owned_project_id(project_id: str, current_user: User, db: AsyncSession) -> uuid.UUID:
    from sqlalchemy import select
    try:
        proj_uuid = uuid.UUID(str(project_id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid project_id UUID") from exc
    proj = (
        await db.execute(select(Project).where(Project.id == proj_uuid, Project.user_id == current_user.id))
    ).scalar_one_or_none()
    if not proj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return proj_uuid


async def _verify_sequence_ownership(sequence_id: str, current_user: User, db: AsyncSession) -> MulticamSequence:
    seq = await multicam_service.get_sequence(sequence_id=sequence_id, db=db)
    if not seq:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Sequence {sequence_id} not found")
    from sqlalchemy import select
    proj = (
        await db.execute(select(Project).where(Project.id == seq.project_id, Project.user_id == current_user.id))
    ).scalar_one_or_none()
    if not proj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Sequence {sequence_id} not found")
    return seq


class AngleInput(BaseModel):
    media_id: Optional[str] = None
    media_asset_id: Optional[str] = None
    label: Optional[str] = None
    name: Optional[str] = None
    camera_name: Optional[str] = None
    sync_offset: float = 0.0
    offset_seconds: float = 0.0

    def model_post_init(self, __context: Any) -> None:
        # Normalize: if media_asset_id not set, copy from media_id
        if not self.media_asset_id and self.media_id:
            self.media_asset_id = self.media_id


class CreateSequenceRequest(BaseModel):
    project_id: str
    name: str
    angles: List[AngleInput] = Field(default_factory=list)
    sync_method: str = "manual"


class CutAngleRequest(BaseModel):
    angle_id: str
    at_time: Optional[float] = None
    timestamp: Optional[float] = None


class FlattenRequest(BaseModel):
    timeline_id: Optional[str] = None


def serialize_angle(angle: MulticamAngle) -> Dict[str, Any]:
    return {
        "id": str(angle.id),
        "sequence_id": str(angle.sequence_id),
        "media_asset_id": str(angle.media_asset_id),
        "name": angle.name,
        "camera_name": angle.camera_name,
        "offset_seconds": float(angle.offset_seconds or 0.0),
        "sync_offset": float(angle.offset_seconds or 0.0),
        "created_at": angle.created_at.isoformat() if angle.created_at else None,
    }


def serialize_sequence(seq: MulticamSequence) -> Dict[str, Any]:
    return {
        "id": str(seq.id),
        "project_id": str(seq.project_id),
        "name": seq.name,
        "sync_method": seq.sync_method.value if hasattr(seq.sync_method, "value") else str(seq.sync_method),
        "active_angle_id": str(seq.active_angle_id) if seq.active_angle_id else None,
        "audio_source_angle_id": str(seq.audio_source_angle_id) if seq.audio_source_angle_id else None,
        "cuts": seq.cuts or [],
        "angles": [serialize_angle(a) for a in (seq.angles or [])],
        "created_at": seq.created_at.isoformat() if seq.created_at else None,
        "updated_at": seq.updated_at.isoformat() if seq.updated_at else None,
    }


@router.get("/")
def get_multicam_info(current_user: User = Depends(get_current_user)):
    return multicam_service.get_info()


@router.post("/sequences")
async def create_multicam_sequence(
    payload: CreateSequenceRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _get_owned_project_id(payload.project_id, current_user, db)
    try:
        raw_angles = [a.model_dump() for a in payload.angles]
        seq = await multicam_service.create_multicam_sequence(
            project_id=payload.project_id,
            name=payload.name,
            angles=raw_angles,
            sync_method=payload.sync_method,
            db=db,
        )
        return serialize_sequence(seq)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to create multicam sequence: {str(exc)}",
        )


@router.post("/sequences/{sequence_id}/cut")
async def cut_to_angle(
    sequence_id: str,
    payload: CutAngleRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _verify_sequence_ownership(sequence_id, current_user, db)
    at_time = payload.at_time if payload.at_time is not None else payload.timestamp
    if at_time is None:
        at_time = 0.0

    try:
        updated_cuts = await multicam_service.cut_to_angle(
            sequence_id=sequence_id,
            angle_id=payload.angle_id,
            at_time=at_time,
            db=db,
        )
        # Return list directly (test expects list)
        if isinstance(updated_cuts, list):
            return updated_cuts
        return updated_cuts if updated_cuts is not None else []
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to cut to angle: {str(exc)}",
        )


@router.post("/sequences/{sequence_id}/flatten")
async def flatten_multicam_sequence(
    sequence_id: str,
    payload: Optional[FlattenRequest] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _verify_sequence_ownership(sequence_id, current_user, db)
    timeline_id = payload.timeline_id if payload else None
    try:
        flattened_timeline = await multicam_service.flatten_multicam(
            sequence_id=sequence_id,
            timeline_id=timeline_id,
            db=db,
        )
        return {
            "status": "ok",
            "sequence_id": sequence_id,
            "timeline": flattened_timeline,
        }
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to flatten multicam sequence: {str(exc)}",
        )


@router.get("/sequences/{sequence_id}/detail")
@router.get("/sequences/detail/{sequence_id}")
async def get_multicam_sequence_detail(
    sequence_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    seq = await _verify_sequence_ownership(sequence_id, current_user, db)
    return serialize_sequence(seq)


@router.get("/sequences/{project_id}")
async def list_multicam_sequences(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _get_owned_project_id(project_id, current_user, db)
    try:
        sequences = await multicam_service.list_sequences(project_id=project_id, db=db)
        return [serialize_sequence(s) for s in sequences]
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to list multicam sequences: {str(exc)}",
        )
