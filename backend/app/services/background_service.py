"""User background option -- har template / auto-editor render par.

User order 2027-01-01: "background change karne ka option hai jaha
user pasand ke hisaab se change kar sake, apna khud ka daal sake,
apna adjust kar le har ek me."

Ye service API/auto-editor/template-flow teeno ke liye ek hi
background contract deta hai:

* ``clean_background`` -- raw dict -> validated cfg (video_engine
  whitelist; galat rang/number par saaf 422 Hinglish error).
* ``resolve_background`` -- type=media par asset project ka hi ho,
  photo/video ho; storage_key server se aata hai (client ka bheja
  key trust nahi hota).
* ``apply_background`` -- clips par lagao: poori video (scope=all)
  ya ek slot (scope=slot, slot_index).
* ``parse_background_instruction`` -- Hinglish bolkar bhi:
  "background neela karo", "gradient background lagao",
  "background blur karo", "apna background lagao",
  "background andhera karo"...

Render core ``video_engine.rendering.background`` me hai; timeline
me sirf ``properties.background`` jata hai, isliye har template
(catalog 200, photo-card, instagram section, bina template
auto-editor) par ek jaisa chalta hai.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MediaAsset, MediaType
from video_engine.rendering.background import (
    GRADIENT_PRESETS, describe_background, validate_background)

__all__ = [
    "BackgroundError", "clean_background", "resolve_background",
    "apply_background", "parse_background_instruction",
    "describe_background", "GRADIENT_PRESETS", "BACKGROUND_SCOPES",
]

BACKGROUND_SCOPES = ("all", "slot")


class BackgroundError(Exception):
    def __init__(self, status_code: int, detail: Any):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


def clean_background(raw: Any) -> Optional[dict[str, Any]]:
    """Raw user dict -> validated cfg | None (type none/missing).

    type=media par asset id/storage_key baad me resolve hota hai
    (background_asset_id alag field se bhi aata hai), isliye yahan
    adjust fields probe se validate hote hain aur asset fields
    resolve_background bhar-ta hai.
    """
    if raw is None:
        return None
    try:
        if isinstance(raw, dict) \
                and str(raw.get("type") or "").lower() == "media" \
                and not (raw.get("media_asset_id")
                         and raw.get("storage_key")):
            probe = {**raw, "media_asset_id": "probe",
                     "storage_key": "probe"}
            cfg = validate_background(probe)
            assert cfg is not None
            if raw.get("media_asset_id"):
                cfg["media_asset_id"] = str(raw["media_asset_id"])
            else:
                cfg.pop("media_asset_id")
            cfg.pop("storage_key")
            return cfg
        return validate_background(raw)
    except ValueError as exc:
        raise BackgroundError(422, str(exc)) from None


async def resolve_background(
    db: AsyncSession, project_id: uuid.UUID,
    cfg: Optional[dict[str, Any]],
    background_asset_id: Optional[uuid.UUID] = None,
) -> Optional[dict[str, Any]]:
    """Media background ka asset verify karo (project-owned photo/video).

    ``background_asset_id`` alag se bhi aa sakta hai (instruction
    "apna background lagao" + upload chuna hua asset).  Storage key
    hamesha DB row se aata hai.
    """
    if cfg is None and background_asset_id is not None:
        cfg = {"type": "media"}
    if not cfg:
        return None
    if cfg["type"] != "media":
        return cfg
    asset_id = background_asset_id
    if asset_id is None and cfg.get("media_asset_id"):
        try:
            asset_id = uuid.UUID(str(cfg["media_asset_id"]))
        except ValueError:
            raise BackgroundError(
                422, "background photo/video ki id galat hai") from None
    if asset_id is None:
        raise BackgroundError(
            422, "Apna background lagane ke liye pehle background "
                 "photo/video upload karke chuno")
    asset = (await db.execute(select(MediaAsset).where(
        MediaAsset.id == asset_id,
        MediaAsset.project_id == project_id))).scalar_one_or_none()
    if asset is None:
        raise BackgroundError(
            404, "Background photo/video is project me nahi mili")
    if asset.media_type not in (MediaType.IMAGE, MediaType.VIDEO):
        raise BackgroundError(
            422, "Background sirf photo ya video ho sakta hai, "
                 f"ye file {asset.media_type.value} hai")
    # Adjust fields validate karo (media cfg abhi adhura ho sakta hai).
    merged = {**cfg, "media_asset_id": str(asset.id),
              "storage_key": asset.storage_key}
    try:
        return validate_background(merged)
    except ValueError as exc:
        raise BackgroundError(422, str(exc)) from None


def apply_background(
    clips: list[dict[str, Any]],
    cfg: Optional[dict[str, Any]],
    *,
    scope: str = "all",
    slot_index: Optional[int] = None,
) -> int:
    """Clips (timeline dicts) par background lagao; kitne par laga.

    scope=all: har video clip (poori video ek background).
    scope=slot: sirf slot_index wala clip (properties.slot_index
    match, warna list position).  User background template ke
    photo-card/nested-zoom/ken-burns background ko hata deta hai --
    pasand user ki hai.
    """
    if not cfg:
        return 0
    if scope not in BACKGROUND_SCOPES:
        raise BackgroundError(
            422, f"background_scope {list(BACKGROUND_SCOPES)} me se "
                 f"chuno, mila {scope!r}")
    if scope == "slot" and slot_index is None:
        raise BackgroundError(
            422, "background_scope 'slot' ke liye background_slot "
                 "(slot number) bhi do")
    applied = 0
    for i, clip in enumerate(clips):
        props = clip.setdefault("properties", {})
        if scope == "slot":
            clip_slot = props.get("slot_index", i)
            if int(clip_slot) != int(slot_index):  # type: ignore[arg-type]
                continue
        props["background"] = dict(cfg)
        for overridden in ("photo_card", "nested_zoom", "ken_burns"):
            props.pop(overridden, None)
        applied += 1
    if scope == "slot" and applied == 0:
        raise BackgroundError(
            422, f"background_slot {slot_index} is video me hai hi "
                 f"nahi (kul {len(clips)} slot hain)")
    return applied


def stamp_background_path(
    props: dict[str, Any], assets: dict[str, Any], storage: Any,
) -> None:
    """Render resolver: media background ko asal file path do.

    Timeline me sirf media_asset_id + storage_key rehta hai; compiler
    ko ``background_path`` chahiye.  Asset project ka na ho ya file
    gayab ho to saaf ValueError -- background chup-chaap nahi hatega.
    """
    cfg = clean_background(props.get("background"))
    if not cfg or cfg["type"] != "media":
        return
    asset = assets.get(str(cfg["media_asset_id"]))
    if asset is None or asset.storage_key != cfg["storage_key"]:
        raise ValueError(
            "Background photo/video is project ki nahi hai; "
            "background dobara chuno")
    path = storage.get_path(asset.storage_key)
    import os
    if not os.path.isfile(path):
        raise ValueError(
            "Background photo/video ki file storage me nahi mili; "
            "dobara upload karo")
    props["background"] = cfg
    props["background_path"] = path


# ── Hinglish instruction parsing ─────────────────────────────────────
# Rang ke naam: Hinglish + English + Devanagari -> hex.
_COLOR_NAMES: dict[str, str] = {
    "neela": "#1E6FDB", "neeli": "#1E6FDB", "blue": "#1E6FDB",
    "नीला": "#1E6FDB",
    "laal": "#D92323", "lal": "#D92323", "red": "#D92323",
    "लाल": "#D92323",
    "hara": "#1E9E4A", "hari": "#1E9E4A", "green": "#1E9E4A",
    "हरा": "#1E9E4A",
    "peela": "#F5C518", "peeli": "#F5C518", "yellow": "#F5C518",
    "पीला": "#F5C518",
    "gulabi": "#F28BB4", "pink": "#F28BB4", "गुलाबी": "#F28BB4",
    "baingani": "#7B2D8B", "purple": "#7B2D8B", "बैंगनी": "#7B2D8B",
    "narangi": "#F97316", "orange": "#F97316", "नारंगी": "#F97316",
    "kaala": "#111111", "kala": "#111111", "black": "#111111",
    "काला": "#111111",
    "safed": "#FFFFFF", "white": "#FFFFFF", "सफ़ेद": "#FFFFFF",
    "sunehra": "#D4A017", "golden": "#D4A017", "gold": "#D4A017",
    "सुनहरा": "#D4A017",
    "aasmaani": "#56CCF2", "sky": "#56CCF2", "आसमानी": "#56CCF2",
    "bhoora": "#8B5A2B", "brown": "#8B5A2B", "भूरा": "#8B5A2B",
    "saleti": "#6B7280", "grey": "#6B7280", "gray": "#6B7280",
    "स्लेटी": "#6B7280",
    "teal": "#0F766E", "maroon": "#7F1D1D", "cream": "#FFF3D6",
}
_BG_WORD = re.compile(r"\bbackground\b|बैकग्राउंड|पृष्ठभूमि")
_NEGATED = re.compile(
    r"background[^,.]{0,24}\b(nahi|nahin|mat|na)\b|"
    r"\b(nahi|nahin|mat|bina|no)\b[^,.]{0,16}background")


def _colour_mentions(text: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for name, hex_value in _COLOR_NAMES.items():
        for m in re.finditer(
                rf"(?<![a-z0-9\u0900-\u097f]){re.escape(name)}"
                rf"(?![a-z0-9\u0900-\u097f])", text):
            found.append((m.start(), hex_value))
    for m in re.finditer(r"#[0-9a-fA-F]{6}\b", text):
        found.append((m.start(), "#" + m.group(0)[1:].upper()))
    return sorted(found)


def parse_background_instruction(
    instruction: str,
) -> Optional[dict[str, Any]]:
    """Bolkar background: instruction -> cfg | None.

    Sirf tab jab 'background' saaf bola gaya ho -- "background
    music" isse trigger nahi hota, aur "background nahi badalna"
    par kuch nahi hota.  type=media par ``needs_asset`` flag aata
    hai; caller upload chune hue asset se resolve karta hai, asset
    na ho to warning deta hai (background invent nahi hota).
    """
    low = (instruction or "").lower()
    # "background music/gaana" background-change nahi hai.
    cleaned = re.sub(r"background\s+(music|gaana|song|bgm)\b", "music",
                     low)
    if not _BG_WORD.search(cleaned):
        return None
    if _NEGATED.search(cleaned):
        return None
    colours = _colour_mentions(cleaned)
    cfg: dict[str, Any] = {}
    if re.search(r"\btransparent\b|पारदर्शी", cleaned):
        cfg = {"type": "transparent"}
    elif re.search(r"\bgradient\b|ग्रेडिएंट", cleaned):
        cfg = {"type": "gradient"}
        preset = next((name for name in GRADIENT_PRESETS
                       if re.search(rf"\b{name}\b", cleaned)), None)
        if preset:
            cfg["preset"] = preset
        if len(colours) >= 1:
            cfg["color"] = colours[0][1]
        if len(colours) >= 2:
            cfg["color2"] = colours[1][1]
        if re.search(r"\b(horizontal|aada|left se right)\b", cleaned):
            cfg["direction"] = "horizontal"
        elif re.search(r"\bdiagonal\b", cleaned):
            cfg["direction"] = "diagonal"
    elif re.search(r"\bblur\b|धुंधला|dhundla", cleaned):
        cfg = {"type": "blur", "blur": 18.0}
        if re.search(r"\b(zyada|bahut|strong|heavy)\b[^,.]{0,12}blur|"
                     r"blur[^,.]{0,12}\b(zyada|bahut)\b", cleaned):
            cfg["blur"] = 32.0
        elif re.search(r"\b(halka|thoda|light)\b[^,.]{0,12}blur|"
                       r"blur[^,.]{0,12}\b(halka|thoda)\b", cleaned):
            cfg["blur"] = 8.0
    elif re.search(r"\b(apna|apni|mera|meri|khud ka|my own)\b"
                   r"[^,.]{0,24}background|background[^,.]{0,24}"
                   r"\b(apni|meri)\b[^,.]{0,12}\b(photo|video)\b",
                   cleaned):
        cfg = {"type": "media", "needs_asset": True}
    elif colours:
        cfg = {"type": "solid", "color": colours[0][1]}
    else:
        return None
    # Adjust bolkar: andhera/halka, zoom, position.
    if re.search(r"background[^,.]{0,24}\b(andhera|dark|kaala karo)\b|"
                 r"\b(andhera|dark)\b[^,.]{0,16}background", cleaned):
        cfg["overlay"] = -0.45
    elif re.search(r"background[^,.]{0,24}\b(halka|light|ujala)\b",
                   cleaned) and cfg["type"] != "blur":
        cfg["overlay"] = 0.35
    if re.search(r"background[^,.]{0,24}\b(zoom|bada karo|badi karo)\b",
                 cleaned):
        cfg["scale"] = 1.5
    if re.search(r"background[^,.]{0,24}\b(upar|top)\b", cleaned):
        cfg["position_y"] = -0.6
    elif re.search(r"background[^,.]{0,24}\b(neeche|bottom)\b", cleaned):
        cfg["position_y"] = 0.6
    if re.search(r"background[^,.]{0,24}\b(left|baayein|bayein)\b",
                 cleaned):
        cfg["position_x"] = -0.6
    elif re.search(r"background[^,.]{0,24}\b(right|daayein|dayein)\b",
                   cleaned):
        cfg["position_x"] = 0.6
    needs_asset = bool(cfg.pop("needs_asset", False))
    if cfg["type"] == "media":
        # Asset resolve caller karega; baaki adjust validate ho jaye.
        probe = {**cfg, "media_asset_id": "probe",
                 "storage_key": "probe"}
        clean = validate_background(probe)
        assert clean is not None
        clean.pop("media_asset_id")
        clean.pop("storage_key")
        clean["needs_asset"] = needs_asset
        return clean
    return validate_background(cfg)
