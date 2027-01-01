"""Background option request model (har template / auto-editor).

Ranges yahan bhi hain taaki galat value par saaf 422 mile; asal
whitelist validation ``video_engine.rendering.background`` me hai
(render par bhi wahi chalta hai -- filter injection nahi).
"""

from __future__ import annotations

import uuid
from typing import Optional

from pydantic import BaseModel, Field


class BackgroundRequest(BaseModel):
    type: str = Field(
        default="none",
        pattern="^(none|solid|gradient|media|blur|transparent)$")
    color: Optional[str] = Field(default=None, max_length=7)
    color2: Optional[str] = Field(default=None, max_length=7)
    preset: Optional[str] = Field(default=None, max_length=32)
    direction: str = Field(
        default="vertical",
        pattern="^(vertical|horizontal|diagonal|diagonal_up)$")
    fit: str = Field(default="fill", pattern="^(fill|fit|stretch)$")
    media_asset_id: Optional[uuid.UUID] = None
    scale: float = Field(default=1.0, ge=0.25, le=4.0)
    position_x: float = Field(default=0.0, ge=-1.0, le=1.0)
    position_y: float = Field(default=0.0, ge=-1.0, le=1.0)
    blur: float = Field(default=0.0, ge=0.0, le=50.0)
    brightness: float = Field(default=0.0, ge=-1.0, le=1.0)
    opacity: float = Field(default=1.0, ge=0.0, le=1.0)
    overlay: float = Field(default=0.0, ge=-1.0, le=1.0)
    fg_scale: float = Field(default=0.86, ge=0.2, le=1.0)
    fg_position_x: float = Field(default=0.0, ge=-1.0, le=1.0)
    fg_position_y: float = Field(default=0.0, ge=-1.0, le=1.0)

    def to_cfg(self) -> dict:
        cfg = self.model_dump(exclude_none=True)
        if cfg.get("media_asset_id") is not None:
            cfg["media_asset_id"] = str(cfg["media_asset_id"])
        return cfg
