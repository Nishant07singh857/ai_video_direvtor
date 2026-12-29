"""Photo-inside-photo (Droste) nested composite + seamless-loop zoom.

The Instagram "photo inside photo" format is NOT a Ken Burns zoom: the
frame contains a masked, bordered copy of the *same* photo inset at a
fixed fraction ``r`` of the frame, that copy contains another copy at
``r**2``, and so on.  The camera then zooms continuously by exactly
``1/r`` over the clip.  At the end of the zoom the inset copy fills the
frame and *its* inset sits exactly where the first inset sat, so the
frame after the last one is identical to the first frame -- a seamless
loop with no visible cut.

Geometry (all levels include their border, scaled by ``r**k``):

* composite is built at ``SS`` x output size (``SS = ceil(1/r)``) so the
  zoomed-in end frame is still full resolution;
* level ``k`` is the source cover-cropped into a
  ``SS*W*r**k`` x ``SS*H*r**k`` box with a white border of
  ``border_frac * SS*W * r**k`` inside that box, centred;
* zoom factor ``f(t) = (1/r) ** (t / T)`` (exponential = constant
  perceived speed), applied as scale-to-``W*f(t)`` + centre crop.
  At ``t=0`` the whole composite is downscaled to ``W``; at ``t=T`` it
  is shown 1:1 and the centre crop is exactly level 1 (with level 2
  inset) -- the same composition as ``t=0`` up to the innermost level,
  which is why ``levels`` defaults to 5 (innermost mismatch is
  ``r**4`` = 1/16 of the frame width at r=0.5, and it is the same
  photo, just one recursion shallower).
"""

from __future__ import annotations

import math
from typing import Any

DEFAULT_INNER_SCALE = 0.5
DEFAULT_LEVELS = 5
DEFAULT_BORDER_FRAC = 0.012
# Composite memory cap: inner_scale=0.25 + levels=8 at 1080x1920 used
# to build a 4320x7680 composite x 8 splits (audit P3-12).  The
# composite may not exceed ~4x the output pixels / 4096px per side;
# levels are reduced (innermost levels are sub-pixel anyway) instead
# of OOM-ing the render.
MAX_COMPOSITE_PIXELS = 16_777_216  # 4096x4096
MAX_COMPOSITE_SIDE = 4096


def validate_nested_zoom(props: Any) -> dict[str, float]:
    """Normalise/validate a clip's ``nested_zoom`` property dict."""
    if not isinstance(props, dict):
        raise ValueError("nested_zoom must be an object")
    try:
        inner = float(props.get("inner_scale", DEFAULT_INNER_SCALE))
        levels = int(props.get("levels", DEFAULT_LEVELS))
        border_frac = float(props.get("border_frac", DEFAULT_BORDER_FRAC))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid nested_zoom: {props!r}") from exc
    if isinstance(props.get("levels"), bool):
        raise ValueError("nested_zoom.levels must be an integer")
    if not (math.isfinite(inner) and 0.25 <= inner <= 0.75):
        raise ValueError("nested_zoom.inner_scale must be in [0.25, 0.75]")
    if not (2 <= levels <= 8):
        raise ValueError("nested_zoom.levels must be in [2, 8]")
    if not (math.isfinite(border_frac) and 0.0 <= border_frac <= 0.05):
        raise ValueError("nested_zoom.border_frac must be in [0, 0.05]")
    return {"inner_scale": inner, "levels": float(levels),
            "border_frac": border_frac}


def _even(value: float) -> int:
    return max(2, int(round(value)) // 2 * 2)


def nested_zoom_filter(
    input_label: str,
    output_label: str,
    *,
    width: int,
    height: int,
    fps: int,
    duration: float,
    prefix: str,
    inner_scale: float = DEFAULT_INNER_SCALE,
    levels: int = DEFAULT_LEVELS,
    border_frac: float = DEFAULT_BORDER_FRAC,
    border_color: str = "white",
) -> str:
    """FFmpeg filter-graph fragment: still image -> nested zoom clip.

    ``input_label`` is a bracketed label (``[0:v]``) carrying a single
    still frame; ``output_label`` is a bare label name.  The fragment
    loops the still, builds the masked composite, and zooms it for
    ``duration`` seconds at ``fps``.  Caller appends trim/setpts.
    """
    cfg = validate_nested_zoom({
        "inner_scale": inner_scale, "levels": levels,
        "border_frac": border_frac})
    r = cfg["inner_scale"]
    n_levels = int(cfg["levels"])
    if duration <= 0 or not math.isfinite(duration):
        raise ValueError("nested_zoom duration must be positive")
    if width <= 0 or height <= 0 or fps <= 0:
        raise ValueError("nested_zoom width/height/fps must be positive")
    ss = max(2, math.ceil(1.0 / r))
    # Cap supersampling so the composite stays inside the memory cap:
    # a smaller ss only softens the zoomed end frame slightly.
    while ss > 1 and (ss * width > MAX_COMPOSITE_SIDE
                      or ss * height > MAX_COMPOSITE_SIDE
                      or ss * ss * width * height > MAX_COMPOSITE_PIXELS):
        ss -= 1
    comp_w, comp_h = ss * width, ss * height
    # Drop innermost levels that would be < 16px (invisible) -- this
    # also bounds the split count for extreme levels/inner_scale.
    while n_levels > 2 and min(comp_w, comp_h) * (r ** (n_levels - 1)) < 16:
        n_levels -= 1
    # Border must halve exactly per level or the loop frame's border is
    # a pixel off: snap the outer border to a multiple of 2**(levels-1).
    unit = 2 ** (n_levels - 1)
    bw0 = int(round(border_frac * comp_w / unit)) * unit
    if border_frac > 0:
        bw0 = max(unit, bw0)
    bw0 = min(bw0, (min(comp_w, comp_h) // 2) - 2)

    parts: list[str] = []
    split_labels = "".join(f"[{prefix}nz_in{k}]" for k in range(n_levels))
    parts.append(f"{input_label}split={n_levels}{split_labels}")
    level_labels: list[str] = []
    level_ws: list[int] = []
    for k in range(n_levels):
        lw = _even(comp_w * (r ** k))
        lh = _even(comp_h * (r ** k))
        level_ws.append(lw)
        bw = bw0 // (2 ** k) if abs(r - 0.5) < 1e-9 else int(
            round(bw0 * (r ** k)))
        bw = max(0, min(bw, (min(lw, lh) // 2) - 2))
        inner_w, inner_h = lw - 2 * bw, lh - 2 * bw
        chain = (
            f"scale={inner_w}:{inner_h}:force_original_aspect_ratio=increase,"
            f"crop={inner_w}:{inner_h},setsar=1"
        )
        if bw > 0:
            chain += f",pad={lw}:{lh}:{bw}:{bw}:color={border_color}"
        label = f"{prefix}nz_lvl{k}"
        parts.append(f"[{prefix}nz_in{k}]{chain}[{label}]")
        level_labels.append(label)
    current = level_labels[0]
    for k in range(1, n_levels):
        out = f"{prefix}nz_comp{k}"
        parts.append(
            f"[{current}][{level_labels[k]}]"
            f"overlay=x=(W-w)/2:y=(H-h)/2[{out}]")
        current = out
    # Continuous exponential zoom 1 -> 1/r over the clip, centre crop.
    # t is frame pts after loop+fps (starts at 0); clamp at duration so
    # a clone-padded tail frame holds the exact loop frame.
    # Zoom by the *actual* level-0/level-1 size ratio (rounding to even
    # pixels makes it differ from 1/r by <1px) so the end crop is
    # exactly level 1.
    zoom_total = level_ws[0] / level_ws[1]
    zoom = f"pow({zoom_total:g},min(t,{duration:g})/{duration:g})"
    parts.append(
        f"[{current}]loop=loop=-1:size=1:start=0,fps={fps},"
        f"scale=w='trunc({width}*({zoom})/2)*2'"
        f":h='trunc({height}*({zoom})/2)*2':eval=frame,"
        f"crop={width}:{height},setsar=1[{output_label}]")
    return ";".join(parts)
