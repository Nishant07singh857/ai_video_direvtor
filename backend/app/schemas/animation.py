"""Animation option request model (har template / auto-editor).

Ranges yahan bhi hain taaki galat value par saaf 422 mile; asal
whitelist validation ``video_engine.rendering.animation`` me hai
(render par bhi wahi chalta hai -- filter injection nahi).
Default ON mazedaar: kuch na bhejo to bhi video jeevant banti
hai; band karna ho to enabled=false bhejo.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AnimationRequest(BaseModel):
    enabled: bool = True
    style: str = Field(
        default="mazedaar",
        pattern="^(mazedaar|professional|shaant)$")
    speed: float = Field(default=1.0, ge=0.25, le=3.0)
    intensity: float = Field(default=1.0, ge=0.0, le=2.0)
    entrance: str = Field(
        default="auto",
        pattern="^(auto|pop|bounce|slide_up|slide_left|slide_right|"
                "flip|fade_zoom|none)$")
    photo_motion: str = Field(
        default="auto",
        pattern="^(auto|zoom_in|zoom_out|pan_left|pan_right|"
                "pan_up|pan_down|none)$")
    text_animation: str = Field(
        default="auto",
        pattern="^(auto|pop|bounce|slide_up|typewriter|"
                "word_by_word|glow|fade|none)$")
    background_fx: str = Field(
        default="auto",
        pattern="^(auto|confetti|stars|shapes|pulse|"
                "gradient_shift|none)$")
    transition_style: str = Field(
        default="auto",
        pattern="^(auto|zoom_punch|whip_pan|cube_flip|page_turn|"
                "fade|none)$")

    def to_cfg(self) -> dict:
        return self.model_dump()
