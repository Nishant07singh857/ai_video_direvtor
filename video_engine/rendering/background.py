"""User-chosen background for any clip/template (2027-01-01 order).

Har template me user apni pasand ka background badal sake, apna khud
ka background (photo/video) daal sake, aur khud adjust kar sake --
ye module usi ka render core hai.  Ek clip ke ``properties.background``
dict ko validate karke FFmpeg filter-graph fragment banata hai:
background layer poori frame bharta hai, main photo/video uske upar
fit box me aata hai (photo-card jaisa, par har template par).

Types
-----
``none``        koi background nahi (compiler ka purana behaviour:
                blur-fill / ken-burns full frame) -- default.
``solid``       ek rang (``color`` #RRGGBB).
``gradient``    do rang (``color`` -> ``color2``) + ``direction``
                (vertical/horizontal/diagonal/diagonal_up).
``media``       user ki apni photo/video (``media_asset_id`` +
                ``storage_key`` timeline me; render par resolver
                ``background_path`` deta hai, compiler extra input
                jodta hai).  Video background loop hota hai.
``blur``        main photo/video ka hi blurred version peeche
                (adjustable blur/brightness/opacity).
``transparent`` background layer nahi; main media fit box me alpha
                ke saath (neeche wali track/black dikhega) -- jahan
                overlay/PiP chahiye wahan lage.

Adjust (sab optional, whitelist ranges -- filter injection nahi):
``fit`` fill|fit|stretch (background media kaise bhare),
``scale`` background zoom 0.25-4, ``position_x``/``position_y``
-1..1 (background shift), ``blur`` 0-50 sigma, ``brightness``
-1..1, ``opacity`` 0-1 (background kitna dikhe; neeche kaala),
``overlay`` -1..1 (negative = dark overlay, positive = light),
``fg_scale`` 0.2-1 (main photo/video frame ka kitna hissa le),
``fg_position_x``/``fg_position_y`` -1..1 (main media shift).

Har value numeric/hex whitelist se guzarta hai; galat value par saaf
ValueError (Hinglish) -- koi bhi string seedha filtergraph me nahi
jaati.
"""

from __future__ import annotations

import math
import re
from typing import Any, Optional

from video_engine.rendering.animation import (
    animation_enabled, entrance_fade, entrance_offsets,
    entrance_rotate, fg_scale_factors, pan_offsets, particles_filter,
    resolve_animation, tuning, validate_animation)

BACKGROUND_TYPES = ("none", "solid", "gradient", "media", "blur",
                    "transparent")
GRADIENT_DIRECTIONS = ("vertical", "horizontal", "diagonal",
                       "diagonal_up")
FIT_MODES = ("fill", "fit", "stretch")

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# name -> (default, lo, hi)
_NUMERIC = {
    "scale": (1.0, 0.25, 4.0),
    "position_x": (0.0, -1.0, 1.0),
    "position_y": (0.0, -1.0, 1.0),
    "blur": (0.0, 0.0, 50.0),
    "brightness": (0.0, -1.0, 1.0),
    "opacity": (1.0, 0.0, 1.0),
    "overlay": (0.0, -1.0, 1.0),
    "fg_scale": (0.86, 0.2, 1.0),
    "fg_position_x": (0.0, -1.0, 1.0),
    "fg_position_y": (0.0, -1.0, 1.0),
}

GRADIENT_PRESETS = {
    "sunset": ("#FF7E5F", "#FEB47B"),
    "ocean": ("#1E3C72", "#2A5298"),
    "neela": ("#0F2027", "#2C5364"),
    "hara": ("#134E5E", "#71B280"),
    "gulabi": ("#EE9CA7", "#FFDDE1"),
    "baingani": ("#41295A", "#2F0743"),
    "sunehra": ("#F7971E", "#FFD200"),
    "kaala": ("#232526", "#414345"),
    "laal": ("#8E0E00", "#1F1C18"),
    "aasmaan": ("#56CCF2", "#2F80ED"),
}


def _hex(value: Any, name: str) -> str:
    text = str(value or "").strip()
    if not _HEX_RE.match(text):
        raise ValueError(
            f"background.{name} #RRGGBB rang hona chahiye "
            f"(jaise #1E90FF), mila {value!r}")
    return "#" + text[1:].upper()


def validate_background(props: Any) -> Optional[dict[str, Any]]:
    """Normalise/validate a clip's ``background`` dict.

    Returns None for missing/``none`` (purana behaviour), else a clean
    dict with every adjust field present.  Raises ValueError with a
    saaf Hinglish message on anything invalid.
    """
    if props is None:
        return None
    if not isinstance(props, dict):
        raise ValueError("background ek object hona chahiye "
                         f"(type/color/...), mila {props!r}")
    btype = str(props.get("type") or "none").strip().lower()
    if btype in ("", "none"):
        return None
    if btype not in BACKGROUND_TYPES:
        raise ValueError(
            f"background.type {list(BACKGROUND_TYPES)} me se chuno, "
            f"mila {btype!r}")
    out: dict[str, Any] = {"type": btype}
    if btype == "solid":
        out["color"] = _hex(props.get("color"), "color")
    elif btype == "gradient":
        preset = str(props.get("preset") or "").strip().lower()
        if preset:
            if preset not in GRADIENT_PRESETS:
                raise ValueError(
                    f"background.preset {sorted(GRADIENT_PRESETS)} me "
                    f"se chuno, mila {preset!r}")
            out["preset"] = preset
            default1, default2 = GRADIENT_PRESETS[preset]
        else:
            default1, default2 = "#1E3C72", "#2A5298"
        out["color"] = _hex(props.get("color") or default1, "color")
        out["color2"] = _hex(props.get("color2") or default2, "color2")
        direction = str(props.get("direction") or "vertical").lower()
        if direction not in GRADIENT_DIRECTIONS:
            raise ValueError(
                f"background.direction {list(GRADIENT_DIRECTIONS)} me "
                f"se chuno, mila {direction!r}")
        out["direction"] = direction
    elif btype == "media":
        asset_id = str(props.get("media_asset_id") or "").strip()
        storage_key = str(props.get("storage_key") or "").strip()
        if not asset_id or not storage_key:
            raise ValueError(
                "background type 'media' ke liye apni background "
                "photo/video upload karke chuno "
                "(media_asset_id + storage_key chahiye)")
        # Ids/keys filtergraph me nahi jaate (sirf resolver path
        # deta hai), phir bhi shape sane rakho.
        if not re.fullmatch(r"[A-Za-z0-9\-]{1,64}", asset_id):
            raise ValueError("background.media_asset_id galat hai")
        if ".." in storage_key or storage_key.startswith("/"):
            raise ValueError("background.storage_key galat hai")
        out["media_asset_id"] = asset_id
        out["storage_key"] = storage_key
    fit = str(props.get("fit") or "fill").strip().lower()
    if fit not in FIT_MODES:
        raise ValueError(
            f"background.fit {list(FIT_MODES)} me se chuno, mila {fit!r}")
    out["fit"] = fit
    for name, (default, lo, hi) in _NUMERIC.items():
        raw = props.get(name, default)
        if isinstance(raw, bool) or raw is None:
            raise ValueError(f"background.{name} number hona chahiye, "
                             f"mila {raw!r}")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValueError(
                f"background.{name} number hona chahiye, mila {raw!r}"
            ) from None
        if not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError(
                f"background.{name} {lo:g} se {hi:g} ke beech hona "
                f"chahiye, mila {value:g}")
        out[name] = value
    if btype == "blur" and out["blur"] <= 0:
        out["blur"] = 18.0  # blur type ka matlab hi blur hai
    return out


def _even(value: float) -> int:
    return max(2, int(round(value)) // 2 * 2)


def _bg_adjust_chain(cfg: dict[str, Any], width: int, height: int) -> str:
    """Blur/brightness/opacity/overlay chain for the background layer.

    Opacity < 1: background ko kaale par blend karo (format alpha +
    colorchannelmixer + overlay on black) -- caller graph me splice
    karta hai, isliye yahan sirf eq/drawbox wale hisse aate hain aur
    opacity alag se handle hota hai.
    """
    parts: list[str] = []
    blur = float(cfg["blur"])
    if blur > 0:
        # Downscale-blur-upscale: full-res gblur 1080x1920 par slow
        # hai; chhota blur upscale par waisa hi dikhta hai.
        sigma = max(1.0, blur / 4.0)
        parts.append(
            f"scale={max(2, width // 4)}:{max(2, height // 4)},"
            f"gblur=sigma={sigma:g},scale={width}:{height}")
    brightness = float(cfg["brightness"])
    if abs(brightness) > 1e-6:
        parts.append(f"eq=brightness={brightness:g}")
    overlay = float(cfg["overlay"])
    if abs(overlay) > 1e-6:
        colour = "white" if overlay > 0 else "black"
        alpha = min(0.9, abs(overlay))
        # drawbox alpha yuv me galat blend karta hai (laal par kaala
        # @0.5 brown ban gaya); rgb me sahi 50% dark hota hai.
        parts.append(
            f"format=rgb24,drawbox=x=0:y=0:w=iw:h=ih:"
            f"color={colour}@{alpha:g}:t=fill,format=yuv420p")
    return ",".join(parts)


def _media_fit_chain(cfg: dict[str, Any], width: int, height: int,
                     parallax: float = 0.0) -> str:
    """Scale/crop/pad a background photo/video to fill the frame,
    honouring fit + zoom (scale) + position shift.  ``parallax`` > 0
    par background halka sa khisakta rehta hai (animation), isliye
    thoda bada scale karke crop window dheere-dheere ghumta hai."""
    fit = cfg["fit"]
    zoom = float(cfg["scale"]) * (1.0 + parallax)
    px = float(cfg["position_x"])
    py = float(cfg["position_y"])
    if fit == "stretch":
        # Zoom ke saath stretch: bada karke centre/shift crop.
        tw, th = _even(width * zoom), _even(height * zoom)
        chain = f"scale={tw}:{th}"
        if tw > width or th > height:
            chain += (f",crop={width}:{height}:"
                      f"x='(iw-{width})*({0.5 + px / 2:g})':"
                      f"y='(ih-{height})*({0.5 + py / 2:g})'")
        elif tw < width or th < height:
            chain += (f",pad={width}:{height}:"
                      f"x='({width}-iw)*({0.5 + px / 2:g})':"
                      f"y='({height}-ih)*({0.5 + py / 2:g})':color=black")
        return chain
    if fit == "fit":
        # Poori photo dikhe, khaali jagah kaali (zoom se bada/chhota).
        tw, th = _even(width * zoom), _even(height * zoom)
        return (f"scale={tw}:{th}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:"
                f"x='({width}-iw)*({0.5 + px / 2:g})':"
                f"y='({height}-ih)*({0.5 + py / 2:g})':color=black")
    # fill: frame bharo, zyada hissa crop (position se shift).
    tw, th = _even(width * zoom), _even(height * zoom)
    if parallax > 0:
        drift_x = width * parallax * 0.32
        drift_y = height * parallax * 0.22
        return (f"scale={tw}:{th}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height}:"
                f"x='min(max(0,(iw-{width})*({0.5 + px / 2:g})"
                f"+{drift_x:g}*sin(t*0.45)),iw-{width})':"
                f"y='min(max(0,(ih-{height})*({0.5 + py / 2:g})"
                f"+{drift_y:g}*cos(t*0.36)),ih-{height})'")
    return (f"scale={tw}:{th}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}:"
            f"x='(iw-{width})*({0.5 + px / 2:g})':"
            f"y='(ih-{height})*({0.5 + py / 2:g})'")


def background_filter(
    cfg: dict[str, Any],
    *,
    fg_label: str,
    bg_input_label: Optional[str],
    out_label: str,
    width: int,
    height: int,
    fps: float,
    duration: float,
    prefix: str,
    fg_is_image: bool,
    animation: Any = None,
    slot_index: int = 0,
    fg_width_frac: Optional[float] = None,
    fg_height_frac: Optional[float] = None,
) -> str:
    """Filter-graph fragment: background + fitted foreground -> out.

    ``fg_label`` is a bracketed label (``[bgsrc0]``) carrying the main
    clip stream (already speed-adjusted, not yet scaled); a still
    image arrives as one frame and is looped here.  ``bg_input_label``
    is the bracketed label of the user's background media input
    (``[3:v]``) for type=media, else None.  Output is exactly
    width x height at fps, duration seconds (caller trims/shifts).
    """
    cfg = validate_background(cfg) or {"type": "none"}
    btype = cfg["type"]
    anim = validate_animation(animation)
    anim_on = animation_enabled(anim)
    resolved = resolve_animation(anim, slot_index) if anim_on else None
    fg_w = _even(width * float(
        fg_width_frac if fg_width_frac is not None
        else cfg.get("fg_scale", 0.86)))
    fg_h = _even(height * float(
        fg_height_frac if fg_height_frac is not None
        else cfg.get("fg_scale", 0.86)))
    fg_px = float(cfg.get("fg_position_x", 0.0))
    fg_py = float(cfg.get("fg_position_y", 0.0))
    dur = max(0.1, float(duration))
    fps_g = f"{float(fps):g}"
    parts: list[str] = []

    # Foreground: fit box me, aspect bana rahe.  Animation ON ho to
    # photo sthir nahi rehti: entrance pop/bounce/flip scale +
    # Ken Burns zoom/pan + halka tilt + fade (sad/static fix).
    fg_chain = []
    if fg_is_image:
        fg_chain.append("loop=loop=-1:size=1:start=0")
    fg_chain.append(
        f"scale={fg_w}:{fg_h}:force_original_aspect_ratio=decrease,"
        f"setsar=1,fps={fps_g}")
    if resolved is not None:
        # Fade/rotate PEHLE: scale eval=frame ke baad frame size
        # badalta hai aur fade/rotate "frame size changed" par
        # render tod dete hain (asal test me pakda).
        rotate = entrance_rotate(resolved)
        fade = entrance_fade(resolved)
        if rotate or fade:
            fg_chain.append("format=yuva420p")
        if fade:
            fg_chain.append(fade)
        if rotate:
            fg_chain.append(rotate)
        factors = fg_scale_factors(resolved, dur)
        if factors is not None:
            fx_expr, fy_expr = factors
            fg_chain.append(
                f"scale=w='max(2,iw*({fx_expr}))'"
                f":h='max(2,ih*({fy_expr}))':eval=frame")
    parts.append(f"{fg_label}{','.join(fg_chain)}[{prefix}fg]")

    if btype == "transparent":
        # Background layer nahi: alpha frame par fg; neeche wali
        # track (ya compiler ka black bg) dikhega.
        parts.append(
            f"color=c=black@0.0:s={width}x{height}:r={fps_g}:d={dur:g},"
            f"format=yuva420p[{prefix}bg]")
    elif btype == "solid":
        colour = "0x" + cfg["color"][1:]
        parts.append(
            f"color=c={colour}:s={width}x{height}:r={fps_g}:d={dur:g}"
            f"[{prefix}bgraw]")
    elif btype == "gradient":
        direction = cfg["direction"]
        x0, y0, x1, y1 = {
            "vertical": (0, 0, 0, height),
            "horizontal": (0, 0, width, 0),
            "diagonal": (0, 0, width, height),
            "diagonal_up": (0, height, width, 0),
        }[direction]
        # Animation: gradient rang dheere-dheere badalta rahe.
        grad_speed = 0.0
        if resolved is not None:
            grad_speed = (0.02 if resolved["background_fx"]
                          == "gradient_shift" else 0.008) \
                * tuning(resolved)["speed"]
        parts.append(
            f"gradients=s={width}x{height}:"
            f"c0=0x{cfg['color'][1:]}:c1=0x{cfg['color2'][1:]}:"
            f"x0={x0}:y0={y0}:x1={x1}:y1={y1}:nb_colors=2:"
            f"speed={grad_speed:g}:"
            f"d={dur:g}:r={fps_g}[{prefix}bgraw]")
    elif btype == "media":
        if not bg_input_label:
            raise ValueError(
                "background media file render tak nahi pahunchi "
                "(background_path resolve nahi hua)")
        # Photo = ek frame loop; video = input -stream_loop se loop
        # hota hai (compiler input options), yahan sirf fit/adjust.
        parallax = (0.07 * tuning(resolved)["intensity"]
                    if resolved is not None else 0.0)
        parts.append(
            f"{bg_input_label}setpts=PTS-STARTPTS,"
            f"{_media_fit_chain(cfg, width, height, parallax)},setsar=1,"
            f"fps={fps_g}[{prefix}bgraw]")
    elif btype == "blur":
        # Main media ka hi blurred version: fg stream split chahiye,
        # isliye caller fg_label ko split karke dusra label deta hai
        # bg_input_label me.
        if not bg_input_label:
            raise ValueError("blur background ke liye main media split "
                             "chahiye")
        blur_cfg = {**cfg, "fit": "fill"}
        loop = "loop=loop=-1:size=1:start=0," if fg_is_image else ""
        parallax = (0.06 * tuning(resolved)["intensity"]
                    if resolved is not None else 0.0)
        parts.append(
            f"{bg_input_label}{loop}"
            f"{_media_fit_chain(blur_cfg, width, height, parallax)},"
            f"setsar=1,fps={fps_g}[{prefix}bgraw]")
    else:  # none -- caller ko yahan aana hi nahi chahiye
        raise ValueError("background_filter type 'none' par nahi chalta")

    if btype != "transparent":
        adjust = _bg_adjust_chain(cfg, width, height)
        opacity = float(cfg["opacity"])
        if opacity < 0.999:
            # Background ko kaale par opacity se blend karo.
            chain = (adjust + "," if adjust else "") + (
                f"format=yuva420p,colorchannelmixer=aa={opacity:g}")
            parts.append(f"[{prefix}bgraw]{chain}[{prefix}bgalpha]")
            parts.append(
                f"color=c=black:s={width}x{height}:r={fps_g}:d={dur:g}"
                f"[{prefix}black]")
            parts.append(
                f"[{prefix}black][{prefix}bgalpha]"
                f"overlay=0:0:shortest=1[{prefix}bg]")
        elif adjust:
            parts.append(f"[{prefix}bgraw]{adjust}[{prefix}bg]")
        else:
            parts.append(f"[{prefix}bgraw]null[{prefix}bg]")

    # Background particles/pulse (confetti/stars/shapes) card ke
    # peeche -- aas-paas jeevant lage, photo dhake nahi.
    bg_final = f"{prefix}bg"
    if resolved is not None:
        particle_graph = particles_filter(
            resolved, in_label=f"[{prefix}bg]",
            out_label=f"{prefix}bgfx", width=width, height=height,
            fps=float(fps), duration=dur, prefix=f"{prefix}fx_")
        if particle_graph:
            parts.append(particle_graph)
            bg_final = f"{prefix}bgfx"

    # Foreground background ke upar, position shift + entrance/pan
    # animation offsets ke saath.
    x_off = y_off = "0"
    if resolved is not None:
        ex, ey = entrance_offsets(resolved, width, height)
        px_off, py_off = pan_offsets(resolved, width, height, dur)
        x_off = f"({ex})+({px_off})"
        y_off = f"({ey})+({py_off})"
    parts.append(
        f"[{bg_final}][{prefix}fg]overlay="
        f"x='(W-w)*({0.5 + fg_px / 2:g})+{x_off}':"
        f"y='(H-h)*({0.5 + fg_py / 2:g})+{y_off}'"
        f":eval=frame:shortest=1,"
        f"setsar=1,fps={fps_g},settb=AVTB[{out_label}]")
    return ";".join(parts)


def describe_background(cfg: Optional[dict[str, Any]]) -> str:
    """Ek line Hinglish me: kya background lagaya (decisions list)."""
    if not cfg:
        return "Background: template ka default (koi badlaav nahi)"
    btype = cfg["type"]
    bits = []
    if btype == "solid":
        bits.append(f"Background rang {cfg['color']} lagaya")
    elif btype == "gradient":
        bits.append(
            f"Background gradient {cfg['color']} -> {cfg['color2']} "
            f"({cfg['direction']}) lagaya")
    elif btype == "media":
        bits.append("Apna upload kiya background photo/video lagaya")
    elif btype == "blur":
        bits.append("Main photo/video ka blurred background lagaya")
    elif btype == "transparent":
        bits.append("Background transparent rakha")
    if cfg.get("fit") != "fill":
        bits.append(f"fit={cfg['fit']}")
    if abs(float(cfg.get("scale", 1.0)) - 1.0) > 1e-6:
        bits.append(f"background zoom {cfg['scale']:g}x")
    if float(cfg.get("blur", 0)) > 0 and btype != "blur":
        bits.append(f"blur {cfg['blur']:g}")
    if abs(float(cfg.get("brightness", 0))) > 1e-6:
        bits.append(f"brightness {cfg['brightness']:+g}")
    if float(cfg.get("opacity", 1.0)) < 0.999:
        bits.append(f"opacity {cfg['opacity']:g}")
    if abs(float(cfg.get("overlay", 0))) > 1e-6:
        bits.append("dark overlay" if cfg["overlay"] < 0
                    else "light overlay")
    if abs(float(cfg.get("fg_scale", 0.86)) - 0.86) > 1e-6:
        bits.append(f"main photo/video size {cfg['fg_scale']:g}")
    return ", ".join(bits)
