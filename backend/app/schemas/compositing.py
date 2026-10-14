"""
Compositing, Animation, Keyframing, and Transition schemas for AI Video Director.
Addresses Phase 13/14/16 gaps: Keyframes, Transitions (xfade), ChromaKey, Masks.
"""

from typing import Literal, Optional, List
from pydantic import BaseModel, Field, ConfigDict


class GraphicsKeyframe(BaseModel):
    time_offset: float = Field(..., description="Seconds from clip start")
    property: Literal["x", "y", "scale", "opacity", "rotation"]
    value: float
    easing: Literal["linear", "ease_in", "ease_out", "ease_in_out"] = "linear"

    model_config = ConfigDict(from_attributes=True)


class GraphicsAnimation(BaseModel):
    in_type: Literal["none", "fade", "slide_left", "slide_right", "slide_up", "scale"] = "none"
    out_type: Literal["none", "fade", "slide_left", "slide_right", "slide_up", "scale"] = "none"
    in_duration: float = Field(0.3, ge=0.0, description="In animation duration in seconds")
    out_duration: float = Field(0.3, ge=0.0, description="Out animation duration in seconds")

    model_config = ConfigDict(from_attributes=True)


class ChromaKeySettings(BaseModel):
    color: str = Field("#00FF00", description="Hex color key, e.g. #00FF00")
    similarity: float = Field(0.3, ge=0.0, le=1.0, description="Color similarity threshold (0-1)")
    blend: float = Field(0.1, ge=0.0, le=1.0, description="Edge blend smoothness (0-1)")

    model_config = ConfigDict(from_attributes=True)


class MaskShape(BaseModel):
    shape: Literal["rectangle", "ellipse"]
    x: float = Field(..., description="Normalized X coordinate (0-1 or pixel coordinate)")
    y: float = Field(..., description="Normalized Y coordinate (0-1 or pixel coordinate)")
    width: float = Field(..., description="Width")
    height: float = Field(..., description="Height")
    feather: float = Field(0.0, ge=0.0, description="Edge feather blur radius")
    invert: bool = Field(False, description="Whether to invert the mask")

    model_config = ConfigDict(from_attributes=True)


class ClipTransition(BaseModel):
    type: Literal["none", "fade", "dissolve", "wipe_left", "wipe_right", "slide_left", "slide_right"]
    duration: float = Field(0.5, ge=0.0, description="Transition duration in seconds")
    easing: Literal["linear", "ease_in", "ease_out"] = "linear"

    model_config = ConfigDict(from_attributes=True)


# Update schemas for applying changes to existing models


class GraphicsKeyframeUpdate(BaseModel):
    time_offset: Optional[float] = None
    property: Optional[Literal["x", "y", "scale", "opacity", "rotation"]] = None
    value: Optional[float] = None
    easing: Optional[Literal["linear", "ease_in", "ease_out", "ease_in_out"]] = None


class GraphicsAnimationUpdate(BaseModel):
    in_type: Optional[Literal["none", "fade", "slide_left", "slide_right", "slide_up", "scale"]] = None
    out_type: Optional[Literal["none", "fade", "slide_left", "slide_right", "slide_up", "scale"]] = None
    in_duration: Optional[float] = Field(None, ge=0.0)
    out_duration: Optional[float] = Field(None, ge=0.0)


class ChromaKeySettingsUpdate(BaseModel):
    color: Optional[str] = None
    similarity: Optional[float] = Field(None, ge=0.0, le=1.0)
    blend: Optional[float] = Field(None, ge=0.0, le=1.0)


class MaskShapeUpdate(BaseModel):
    shape: Optional[Literal["rectangle", "ellipse"]] = None
    x: Optional[float] = None
    y: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    feather: Optional[float] = Field(None, ge=0.0)
    invert: Optional[bool] = None


class ClipTransitionUpdate(BaseModel):
    type: Optional[Literal["none", "fade", "dissolve", "wipe_left", "wipe_right", "slide_left", "slide_right"]] = None
    duration: Optional[float] = Field(None, ge=0.0)
    easing: Optional[Literal["linear", "ease_in", "ease_out"]] = None


class CompositingSettingsUpdate(BaseModel):
    position_x: Optional[float] = None
    position_y: Optional[float] = None
    scale_x: Optional[float] = None
    scale_y: Optional[float] = None
    rotation: Optional[float] = None
    opacity: Optional[float] = Field(None, ge=0.0, le=1.0)
    blend_mode: Optional[str] = None
    chroma_key: Optional[ChromaKeySettings] = None
    masks: Optional[List[MaskShape]] = None
    transition: Optional[ClipTransition] = None
    keyframes: Optional[List[GraphicsKeyframe]] = None
    animation: Optional[GraphicsAnimation] = None

    model_config = ConfigDict(from_attributes=True)
