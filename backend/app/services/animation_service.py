"""Animation option -- har template / auto-editor render par.

User order 2027-01-01: "animation bhi karwao app se kyuki bahut
sad lag raha".  Video static/sad lagti thi: photo-card par photo
sthir, text sirf fade, background bhi sthir.

Ye service API/auto-editor/template-flow teeno ke liye ek hi
animation contract deta hai:

* ``clean_animation`` -- raw dict -> validated cfg (video_engine
  whitelist; galat value par saaf 422 Hinglish error).
* ``default_animation`` -- kuch na bola jaye to default ON
  mazedaar (user band/slow/tez kar sakta hai).
* ``apply_animation`` -- clips + graphics layers par stamp:
  har clip ko slot pattern ke hisaab se entrance/motion, har text
  layer ko text animation.  Animated transition bhi yahin se
  (photo-card hard cut ki jagah zoom punch/whip pan, duration
  compensate karke taaki advertised samay exact rahe).
* ``parse_animation_instruction`` -- Hinglish bolkar bhi:
  "animation tez karo", "bounce animation lagao",
  "animation band karo", "confetti lagao"...

Render core ``video_engine.rendering.animation`` me hai; timeline
me sirf ``properties.animation`` + graphics ``animation`` jata
hai, isliye har template (catalog 200, photo-card, instagram
section, bina template auto-editor) par ek jaisa chalta hai.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Optional

from video_engine.rendering.animation import (
    DEFAULT_ANIMATION, animation_enabled, describe_animation,
    resolve_animation, validate_animation)

__all__ = [
    "AnimationError", "clean_animation", "default_animation",
    "apply_animation", "parse_animation_instruction",
    "describe_animation", "animation_enabled",
]


class AnimationError(Exception):
    def __init__(self, status_code: int, detail: Any):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


def clean_animation(raw: Any) -> Optional[dict[str, Any]]:
    """Raw user dict -> validated cfg | None (stamp nahi hua)."""
    try:
        return validate_animation(raw)
    except ValueError as exc:
        raise AnimationError(422, str(exc)) from None


def default_animation() -> dict[str, Any]:
    """Default ON mazedaar -- video jeevant lage, sad nahi."""
    return copy.deepcopy(DEFAULT_ANIMATION)


def resolve_animation_config(
    raw: Any, instruction: str = "",
) -> dict[str, Any]:
    """Final cfg: user ka explicit > bolkar manga > default ON.

    Frontend hamesha animation bhejta hai (OFF bhi), isliye explicit
    cfg jeet-ta hai; instruction sirf tab jab cfg aaya hi nahi.
    """
    cfg = clean_animation(raw)
    if cfg is not None:
        return cfg
    parsed = parse_animation_instruction(instruction)
    if parsed is not None:
        return parsed
    return default_animation()


def apply_animation(
    clips: list[dict[str, Any]],
    graphics: Optional[list[dict[str, Any]]] = None,
    cfg: Optional[dict[str, Any]] = None,
) -> int:
    """Clips + text layers par animation stamp karo.

    Har clip ko poora cfg milta hai (compiler slot pattern se
    entrance/motion chunta hai); text layer ko uske slot ke hisaab
    se concrete text animation.  Band ho to bhi stamp hota hai
    (enabled=false) taaki compiler purana static chalaye aur
    "band kiya" saaf dikhe.  Kitne clip par laga, wo return.
    """
    if cfg is None:
        cfg = default_animation()
    applied = 0
    for i, clip in enumerate(clips):
        props = clip.setdefault("properties", {})
        slot = props.get("slot_index", i)
        try:
            slot = int(slot)
        except (TypeError, ValueError):
            slot = i
        props["animation"] = {**cfg, "slot_index": slot}
        applied += 1
    for layer in graphics or []:
        if not isinstance(layer, dict):
            continue
        if layer.get("layer_type") not in ("text", "subtitle",
                                           "lower_third"):
            continue
        if not animation_enabled(cfg):
            layer["animation"] = {"type": "fade", "duration": 0.25}
            continue
        start = float(layer.get("start_time") or 0.0)
        # Text ka slot uske start time se andaaza: har segment ka
        # text alag pattern le (bounce/pop/slide cycle).
        slot = int(start // 1.5)
        resolved = resolve_animation(cfg, slot)
        layer["animation"] = {
            "type": resolved["text_animation"],
            "duration": 0.5,
            "speed": cfg["speed"],
            "intensity": cfg["intensity"],
        }
        if resolved["text_animation"] == "glow":
            layer["text_style"] = "3d"
    return applied


def animated_transition(
    cfg: Optional[dict[str, Any]], slot_index: int,
    clip_duration: float, next_duration: float,
) -> Optional[dict[str, Any]]:
    """Slot ke liye animated transition (zoom punch/whip pan/...).

    None = hard cut rakho (animation band ya transition none).
    Duration chhota (0.22-0.4s) taaki beat na mare; caller clip
    duration me compensate karta hai taaki total exact rahe.
    """
    if not animation_enabled(cfg):
        return None
    resolved = resolve_animation(cfg, slot_index)  # type: ignore[arg-type]
    ttype = resolved["transition_style"]
    if ttype == "none":
        return None
    speed = float(cfg.get("speed", 1.0))  # type: ignore[union-attr]
    base = {"zoom_punch": 0.32, "whip_pan": 0.24, "cube_flip": 0.4,
            "page_turn": 0.4, "fade": 0.35}.get(ttype, 0.3)
    tdur = min(base / speed, 0.45 * clip_duration,
               0.45 * next_duration)
    if tdur < 0.08:
        return None
    return {"type": ttype, "duration": round(tdur, 3),
            "why": "animation transition (beat par lively badlav)"}


# ── Hinglish instruction parsing ─────────────────────────────────────
_ANIM_WORD = re.compile(
    r"\banimation\b|\banimate\b|एनिमेशन|"
    r"\bhilna\b|\bhilao\b|\bbounce\b|\bconfetti\b")
_OFF = re.compile(
    r"animation[^,.]{0,24}\b(band|nahi|nahin|mat|off|hatao)\b|"
    r"\b(band|bina|no|mat)\b[^,.]{0,16}animation|"
    r"\bstatic\b[^,.]{0,16}\b(rakho|chahiye)\b")


def parse_animation_instruction(
    instruction: str,
) -> Optional[dict[str, Any]]:
    """Bolkar animation: instruction -> cfg | None.

    Sirf tab jab animation saaf bola gaya ho -- "3d animation"
    purana three_d intent hai, wo bhi mazedaar animation dega.
    Kuch na bola jaye to None (caller default ON lagata hai).
    """
    low = (instruction or "").lower()
    if not _ANIM_WORD.search(low):
        return None
    cfg: dict[str, Any] = dict(DEFAULT_ANIMATION)
    if _OFF.search(low):
        cfg["enabled"] = False
        return validate_animation(cfg)
    # Style
    if re.search(r"\b(professional|pro|corporate|formal)\b", low):
        cfg["style"] = "professional"
    elif re.search(r"\b(shaant|shant|calm|slow animation|halki)\b",
                   low):
        cfg["style"] = "shaant"
    # Speed: tez/dheere
    if re.search(r"animation[^,.]{0,24}\b(tez|fast|jaldi)\b|"
                 r"\b(tez|fast)\b[^,.]{0,16}animation", low):
        cfg["speed"] = 1.8
    elif re.search(r"animation[^,.]{0,24}\b(dheere|dhire|slow)\b|"
                   r"\b(dheere|slow)\b[^,.]{0,16}animation", low):
        cfg["speed"] = 0.55
        if cfg["style"] == "mazedaar":
            cfg["style"] = "shaant"
    # Intensity: zyada dhamaka / halka
    if re.search(r"\b(bahut|zyada|full|dhamaka|mast)\b[^,.]{0,20}"
                 r"animation|animation[^,.]{0,20}\b(zyada|bahut)\b",
                 low):
        cfg["intensity"] = 1.6
    elif re.search(r"\b(halka|halki|thoda|subtle)\b[^,.]{0,20}"
                   r"animation", low):
        cfg["intensity"] = 0.55
    # Entrance chunav
    for word, entrance in (
            ("bounce", "bounce"), ("pop", "pop"),
            ("slide", "slide_up"), ("flip", "flip"),
            ("fade zoom", "fade_zoom")):
        if re.search(rf"\b{word}\b", low):
            cfg["entrance"] = entrance
            break
    # Text animation
    if re.search(r"\btypewriter\b", low):
        cfg["text_animation"] = "typewriter"
    elif re.search(r"\b(word by word|shabd shabd)\b", low):
        cfg["text_animation"] = "word_by_word"
    elif re.search(r"\bglow\b", low):
        cfg["text_animation"] = "glow"
    # Background fx
    if re.search(r"\bconfetti\b", low):
        cfg["background_fx"] = "confetti"
    elif re.search(r"\b(taare|stars|sitara)\b", low):
        cfg["background_fx"] = "stars"
    elif re.search(r"\b(shapes|gole|gol gole)\b", low):
        cfg["background_fx"] = "shapes"
    elif re.search(r"\bpulse\b", low):
        cfg["background_fx"] = "pulse"
    # Transition
    if re.search(r"\b(zoom punch|punch transition)\b", low):
        cfg["transition_style"] = "zoom_punch"
    elif re.search(r"\b(whip|whip pan)\b", low):
        cfg["transition_style"] = "whip_pan"
    elif re.search(r"\bcube\b", low):
        cfg["transition_style"] = "cube_flip"
    return validate_animation(cfg)
