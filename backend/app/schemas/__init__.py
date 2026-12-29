from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class UserBase(BaseModel):
    email: EmailStr
    full_name: Optional[str] = Field(None, max_length=255)


class UserCreate(UserBase):
    password: str = Field(..., min_length=8)

    @field_validator("password")
    @classmethod
    def _password_within_bcrypt_limit(cls, value: str) -> str:
        # bcrypt only uses the first 72 bytes; silently truncating made
        # distinct long passwords collide on their prefix (L-2).
        if len(value.encode("utf-8")) > 72:
            raise ValueError("password must be at most 72 bytes")
        return value


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(None, max_length=255)
    is_active: Optional[bool] = None


class UserResponse(UserBase):
    id: UUID
    is_active: bool
    is_superuser: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenData(BaseModel):
    sub: Optional[str] = None


class ProjectBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=10000)
    platform: Optional[str] = Field(None, pattern="^(youtube|instagram|shorts)$")


class ProjectCreate(ProjectBase):
    ...


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = Field(None, max_length=10000)
    platform: Optional[str] = Field(None, pattern="^(youtube|instagram|shorts)$")
    status: Optional[str] = Field(None, pattern="^(draft|processing|completed|failed)$")


class ProjectResponse(ProjectBase):
    id: UUID
    user_id: UUID
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ProjectListResponse(BaseModel):
    projects: list[ProjectResponse]
    total: int
    page: int
    page_size: int


# Media schemas
class MediaAssetBase(BaseModel):
    original_filename: str
    media_type: str
    mime_type: str
    file_size: int
    checksum: str


class MediaAssetCreate(MediaAssetBase):
    storage_key: str


class MediaAssetUpdate(BaseModel):
    status: Optional[str] = None
    error_message: Optional[str] = None


class MediaAssetResponse(MediaAssetBase):
    id: UUID
    project_id: UUID
    # Owner-authenticated routes only (upload/list/get in api/media.py all
    # verify project ownership; no public/review endpoint uses this schema).
    # Clients need it to build timeline clips via raw PATCH, whose render
    # resolver requires source.storage_key.
    storage_key: str
    status: str
    error_message: Optional[str] = None
    duration: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[float] = None
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    bitrate: Optional[int] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class MediaAssetListResponse(BaseModel):
    media_assets: list[MediaAssetResponse]
    total: int
    page: int
    page_size: int

# Style Cloning schemas
from .styles import (
    StyleCloneBase,
    StyleCloneCreate,
    StyleCloneExtractRequest,
    StyleCloneUpdate,
    StyleCloneResponse,
    StyleCloneListResponse,
)

# Compositing, Keyframes, Transitions, ChromaKey, Masks schemas
from .compositing import (
    GraphicsKeyframe,
    GraphicsAnimation,
    ChromaKeySettings,
    MaskShape,
    ClipTransition,
    GraphicsKeyframeUpdate,
    GraphicsAnimationUpdate,
    ChromaKeySettingsUpdate,
    MaskShapeUpdate,
    ClipTransitionUpdate,
    CompositingSettingsUpdate,
)
