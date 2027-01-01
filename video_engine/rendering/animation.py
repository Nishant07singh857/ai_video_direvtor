"""Lively animation system -- video sad/static na lage (2027-01-01).

User order: "animation bhi karwao app se kyuki bahut sad lag raha".
Pehle photo-card/background mode me photo bilkul sthir thi, text
sirf fade hota tha, background bhi static -- video sad lagti thi.

Ye module animation ka render core hai.  Ek clip ke
``properties.animation`` dict ko validate karke FFmpeg expression
helpers deta hai:

* photo motion -- Ken Burns zoom-in/out, pan left/right/up/down
  (background mode me bhi foreground photo animate hoti hai,
  background halka parallax move karta hai)
* card/slot entrance -- pop (overshoot scale), bounce, slide-in
  (neeche/left/right se), flip (horizontal squeeze), fade+zoom;
  har slot alag pattern (auto) ya user ka chuna hua
* text animation -- pop, bounce, slide-up, typewriter,
  word-by-word, glow pulse, fade (compiler drawtext me)
* background animation -- gradient rang dheere badle, confetti /
  stars / shapes particles (original generated, koi asset copy
  nahi), rang pulse
* style preset -- mazedaar (default, jeevant), professional
  (subtle slide/fade), shaant (slow ken-burns + fade)
* speed (tez-dheere) + intensity control, band karne ka option

Default ON auto-editor/template-flow stamp karta hai; compiler me
animation dict na ho to purana behaviour (manual timeline toote
nahi).  Har value whitelist se guzarta hai -- koi string seedha
filtergraph me nahi jaati.
"""

from __future__ import annotations

import math
from typing import Any, Optional

ANIMATION_STYLES = ("mazedaar", "professional", "shaant")
ENTRANCES = ("auto", "pop", "bounce", "slide_up", "slide_left",
             "slide_right", "flip", "fade_zoom", "none")
PHOTO_MOTIONS = ("auto", "zoom_in", "zoom_out", "pan_left",
                 "pan_right", "pan_up", "pan_down", "none")
TEXT_ANIMATIONS = ("auto", "pop", "bounce", "slide_up", "typewriter",
                   "word_by_word", "glow", "fade", "none")
BACKGROUND_FX = ("auto", "confetti", "stars", "shapes", "pulse",
                 "gradient_shift", "none")
TRANSITION_STYLES = ("auto", "zoom_punch", "whip_pan", "cube_flip",
                     "page_turn", "fade", "none")

DEFAULT_ANIMATION: dict[str, Any] = {
    "enabled": True,
    "style": "mazedaar",
    "speed": 1.0,
    "intensity": 1.0,
    "entrance": "auto",
    "photo_motion": "auto",
    "text_animation": "auto",
    "background_fx": "auto",
    "transition_style": "auto",
}

# Style -> auto pattern (slot index se cycle hota hai, har slot alag).
_PATTERNS: dict[str, dict[str, tuple[str, ...]]] = {
    "mazedaar": {
        "entrance": ("bounce", "pop", "slide_up", "flip",
                     "slide_left", "slide_right"),
        "photo_motion": ("zoom_in", "pan_right", "zoom_out",
                         "pan_left", "zoom_in", "pan_up"),
        "text_animation": ("bounce", "pop", "slide_up", "pop"),
        "background_fx": ("confetti", "stars", "shapes", "stars"),
        "transition_style": ("zoom_punch", "whip_pan", "cube_flip",
                             "zoom_punch", "page_turn"),
    },
    "professional": {
        "entrance": ("slide_up", "fade_zoom", "slide_left",
                     "fade_zoom"),
        "photo_motion": ("zoom_in", "pan_right", "zoom_in",
                         "pan_left"),
        "text_animation": ("slide_up", "fade", "slide_up"),
        "background_fx": ("gradient_shift", "pulse"),
        "transition_style": ("page_turn", "fade", "zoom_punch"),
    },
    "shaant": {
        "entrance": ("fade_zoom",),
        "photo_motion": ("zoom_in",),
        "text_animation": ("fade",),
        "background_fx": ("stars", "pulse"),
        "transition_style": ("fade",),
    },
}

# Style ke base amplitude/speed gunaank.
_STYLE_TUNING = {
    # entrance_dur, zoom_amt, particle_count_scale, text_dur
    "mazedaar": (0.55, 0.14, 1.0, 0.5),
    "professional": (0.45, 0.08, 0.6, 0.4),
    "shaant": (0.9, 0.06, 0.5, 0.8),
}

_CONFETTI_COLORS = ("FFD166", "EF476F", "06D6A0", "118AB2",
                    "F78C6B", "C77DFF", "FF8FA3", "4CC9F0")
_STAR_COLORS = ("FFFFFF", "FFE9A8", "BDE0FE", "FFC8DD")
_SHAPE_COLORS = ("FFD166", "06D6A0", "EF476F", "4CC9F0", "C77DFF")


def _choice(props: dict, name: str, allowed: tuple[str, ...]) -> str:
    value = str(props.get(name) or "auto").strip().lower()
    if value not in allowed:
        raise ValueError(
            f"animation.{name} {list(allowed)} me se chuno, "
            f"mila {value!r}")
    return value


def _number(props: dict, name: str, default: float,
            lo: float, hi: float) -> float:
    raw = props.get(name, default)
    if isinstance(raw, bool) or raw is None:
        raise ValueError(f"animation.{name} number hona chahiye, "
                         f"mila {raw!r}")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(
            f"animation.{name} number hona chahiye, mila {raw!r}"
        ) from None
    if not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError(
            f"animation.{name} {lo:g} se {hi:g} ke beech hona "
            f"chahiye, mila {value:g}")
    return value


def validate_animation(props: Any) -> Optional[dict[str, Any]]:
    """Normalise/validate a clip's ``animation`` dict.

    None = animation stamp hi nahi hua (compiler ka purana
    behaviour).  Dict aaya to poora cfg banta hai; ``enabled``
    false par bhi cfg rehta hai taaki "band karo" saaf dikhe.
    Galat value par saaf Hinglish ValueError.
    """
    if props is None:
        return None
    if isinstance(props, bool):
        return {**DEFAULT_ANIMATION, "enabled": props}
    if not isinstance(props, dict):
        raise ValueError("animation ek object hona chahiye "
                         f"(style/speed/...), mila {props!r}")
    enabled = props.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("animation.enabled true/false hona chahiye, "
                         f"mila {enabled!r}")
    style = str(props.get("style") or "mazedaar").strip().lower()
    if style not in ANIMATION_STYLES:
        raise ValueError(
            f"animation.style {list(ANIMATION_STYLES)} me se chuno, "
            f"mila {style!r}")
    return {
        "enabled": enabled,
        "style": style,
        "speed": _number(props, "speed", 1.0, 0.25, 3.0),
        "intensity": _number(props, "intensity", 1.0, 0.0, 2.0),
        "entrance": _choice(props, "entrance", ENTRANCES),
        "photo_motion": _choice(props, "photo_motion", PHOTO_MOTIONS),
        "text_animation": _choice(props, "text_animation",
                                  TEXT_ANIMATIONS),
        "background_fx": _choice(props, "background_fx",
                                 BACKGROUND_FX),
        "transition_style": _choice(props, "transition_style",
                                    TRANSITION_STYLES),
    }


def animation_enabled(cfg: Optional[dict[str, Any]]) -> bool:
    return bool(cfg and cfg.get("enabled")
                and float(cfg.get("intensity", 1.0)) > 0)


def resolve_animation(
    cfg: dict[str, Any], slot_index: int = 0,
) -> dict[str, Any]:
    """Auto fields ko style pattern se concrete banao (har slot alag)."""
    style = cfg.get("style", "mazedaar")
    pattern = _PATTERNS.get(style, _PATTERNS["mazedaar"])
    out = dict(cfg)
    for field, cycle in pattern.items():
        if out.get(field) in (None, "auto"):
            out[field] = cycle[abs(int(slot_index)) % len(cycle)]
    return out


def tuning(cfg: dict[str, Any]) -> dict[str, float]:
    """Entrance duration / zoom amount / particle scale, speed aur
    intensity ke hisaab se."""
    base_dur, zoom_amt, particle_scale, text_dur = _STYLE_TUNING.get(
        cfg.get("style", "mazedaar"), _STYLE_TUNING["mazedaar"])
    speed = max(0.25, float(cfg.get("speed", 1.0)))
    intensity = float(cfg.get("intensity", 1.0))
    return {
        "entrance_dur": base_dur / speed,
        "text_dur": text_dur / speed,
        "zoom_amt": zoom_amt * intensity,
        "particle_scale": particle_scale * min(1.5, intensity),
        "speed": speed,
        "intensity": intensity,
    }


def _g(value: float) -> str:
    return f"{float(value):g}"


def entrance_offsets(
    resolved: dict[str, Any], width: int, height: int,
) -> tuple[str, str]:
    """Entrance ke liye overlay x/y offset expressions (t = clip
    local time).  Base position ke upar judte hain."""
    entrance = resolved.get("entrance", "none")
    tune = tuning(resolved)
    dur = tune["entrance_dur"]
    amp = tune["intensity"]
    # u = entrance progress 0..1 (clamped), ease-out cubic.
    u = f"min(1,t/{_g(dur)})"
    ease = f"(1-pow(1-{u},3))"
    if entrance == "slide_up":
        return "0", f"{_g(height * 0.55 * amp)}*(1-{ease})"
    if entrance == "slide_left":
        return f"-{_g(width * 0.7 * amp)}*(1-{ease})", "0"
    if entrance == "slide_right":
        return f"{_g(width * 0.7 * amp)}*(1-{ease})", "0"
    if entrance == "bounce":
        # Neeche se aakar bounce settle: damped cosine.
        return "0", (f"{_g(height * 0.34 * amp)}"
                     f"*exp(-3.2*{u})*cos(6.2832*{u}*1.15)")
    if entrance == "pop":
        return "0", f"{_g(height * 0.05 * amp)}*(1-{ease})"
    return "0", "0"


def fg_scale_factors(
    resolved: dict[str, Any], duration: float,
) -> Optional[tuple[str, str]]:
    """Foreground scale factor expressions (x, y) t ke hisaab se:
    entrance pop/flip/fade-zoom + continuous photo motion zoom.
    None = scale animation nahi."""
    entrance = resolved.get("entrance", "none")
    motion = resolved.get("photo_motion", "none")
    tune = tuning(resolved)
    dur = tune["entrance_dur"]
    u = f"min(1,t/{_g(dur)})"
    fx = fy = "1"
    if entrance == "pop":
        # easeOutBack overshoot: 0.3 -> 1.08 -> 1
        back = (f"(1+2.7*pow({u}-1,3)+1.7*pow({u}-1,2))")
        fx = fy = f"max(0.05,0.3+0.7*{back})"
    elif entrance == "flip":
        # Horizontal squeeze khulta hai, halka overshoot.
        fx = f"max(0.06,sin(1.5708*{u})+0.06*sin(3.1416*{u}))"
        fy = f"(0.92+0.08*{u})"
    elif entrance == "fade_zoom":
        fx = fy = f"(0.86+0.14*(1-pow(1-{u},3)))"
    elif entrance == "bounce":
        # Landing par halka squash.
        squash = (f"(1-0.07*{_g(tune['intensity'])}"
                  f"*exp(-3.2*{u})*abs(sin(6.2832*{u}*1.15)))")
        fx = f"(2-{squash})"
        fy = squash
    # Continuous photo motion (Ken Burns) poori clip duration par.
    clip_dur = max(0.2, float(duration))
    zoom_amt = tune["zoom_amt"]
    if motion == "zoom_in" and zoom_amt > 0:
        z = f"(1+{_g(zoom_amt)}*min(1,t/{_g(clip_dur)}))"
        fx = f"({fx})*{z}"
        fy = f"({fy})*{z}"
    elif motion == "zoom_out" and zoom_amt > 0:
        z = (f"(1+{_g(zoom_amt)}"
             f"*(1-min(1,t/{_g(clip_dur)})))")
        fx = f"({fx})*{z}"
        fy = f"({fy})*{z}"
    if fx == "1" and fy == "1":
        return None
    return fx, fy


def pan_offsets(
    resolved: dict[str, Any], width: int, height: int,
    duration: float,
) -> tuple[str, str]:
    """Photo pan ke overlay offset expressions (poori clip par
    dheere-dheere khisakta hai)."""
    motion = resolved.get("photo_motion", "none")
    tune = tuning(resolved)
    clip_dur = max(0.2, float(duration))
    prog = f"(min(1,t/{_g(clip_dur)})-0.5)"
    amp_x = width * 0.045 * tune["intensity"]
    amp_y = height * 0.035 * tune["intensity"]
    if motion == "pan_left":
        return f"-{_g(amp_x)}*{prog}*2", "0"
    if motion == "pan_right":
        return f"{_g(amp_x)}*{prog}*2", "0"
    if motion == "pan_up":
        return "0", f"-{_g(amp_y)}*{prog}*2"
    if motion == "pan_down":
        return "0", f"{_g(amp_y)}*{prog}*2"
    return "0", "0"


def entrance_fade(resolved: dict[str, Any]) -> Optional[str]:
    """Entrance alpha fade filter (fade_zoom/slide/pop par)."""
    if resolved.get("entrance") in ("fade_zoom", "slide_up",
                                    "slide_left", "slide_right",
                                    "pop", "flip"):
        dur = tuning(resolved)["entrance_dur"]
        return f"fade=t=in:st=0:d={_g(dur * 0.8)}:alpha=1"
    return None


def entrance_rotate(resolved: dict[str, Any]) -> Optional[str]:
    """Bounce/flip par halka tilt jo settle hota hai."""
    if resolved.get("entrance") in ("bounce", "flip"):
        tune = tuning(resolved)
        dur = tune["entrance_dur"]
        amp = 0.045 * tune["intensity"]
        return (f"rotate='{_g(amp)}*exp(-3*t/{_g(dur)})"
                f"*sin(6.2832*t/{_g(dur)})'"
                ":c=none:ow='iw*1.06':oh='ih*1.06'")
    return None


def particles_filter(
    resolved: dict[str, Any], *, in_label: str, out_label: str,
    width: int, height: int, fps: float, duration: float,
    prefix: str,
) -> Optional[str]:
    """Background particles (confetti/stars/shapes) ya pulse.

    Original generated pieces overlay hote hain -- koi copyrighted
    asset nahi.  Pulse/gradient_shift yahan sirf brightness pulse
    deta hai (gradient shift background.py gradients speed se).
    """
    fx = resolved.get("background_fx", "none")
    if fx in ("none", "gradient_shift"):
        return None
    tune = tuning(resolved)
    speed = tune["speed"]
    dur = max(0.2, float(duration))
    fps_g = _g(fps)
    if fx == "pulse":
        amp = 0.045 * tune["intensity"]
        return (f"{in_label}eq=brightness="
                f"'{_g(amp)}*sin(6.2832*t*{_g(0.5 * speed)})'"
                f":eval=frame[{out_label}]")
    scale = tune["particle_scale"]
    parts: list[str] = []
    prev = in_label
    if fx == "confetti":
        count = max(6, int(round(14 * scale)))
        pw = max(6, int(width * 0.013))
        ph = max(8, int(width * 0.019))
        for i in range(count):
            colour = _CONFETTI_COLORS[i % len(_CONFETTI_COLORS)]
            x0 = (i * 137 + 41) % max(50, width - pw)
            fall = (150 + (i % 5) * 55) * speed * height / 1920
            sway = (16 + (i % 4) * 10) * width / 1080
            phase = i * 1.7
            parts.append(
                f"color=c=0x{colour}:s={pw}x{ph}:r={fps_g}:d={_g(dur)},"
                f"format=yuva420p,"
                f"rotate='0.7*sin(t*{_g(3 * speed)}+{_g(phase)})'"
                f":c=none:ow={pw * 2}:oh={ph * 2}[{prefix}p{i}]")
            parts.append(
                f"{prev}[{prefix}p{i}]overlay="
                f"x='{_g(x0)}+{_g(sway)}*sin(t*{_g(2.2 * speed)}"
                f"+{_g(phase)})'"
                f":y='mod(t*{_g(fall)}+{i * 173},"
                f"{height + 80})-40':eval=frame[{prefix}o{i}]")
            prev = f"[{prefix}o{i}]"
    elif fx == "stars":
        count = max(8, int(round(18 * scale)))
        size = max(3, int(width * 0.005))
        for i in range(count):
            colour = _STAR_COLORS[i % len(_STAR_COLORS)]
            x0 = (i * 211 + 67) % max(50, width - size)
            drift = (26 + (i % 4) * 14) * speed * height / 1920
            sway = (8 + (i % 3) * 6) * width / 1080
            phase = i * 2.3
            parts.append(
                f"color=c=0x{colour}@0.85:s={size}x{size}:"
                f"r={fps_g}:d={_g(dur)},format=yuva420p"
                f"[{prefix}p{i}]")
            parts.append(
                f"{prev}[{prefix}p{i}]overlay="
                f"x='{_g(x0)}+{_g(sway)}*sin(t*{_g(1.4 * speed)}"
                f"+{_g(phase)})'"
                f":y='mod(t*{_g(drift)}+{i * 149},"
                f"{height + 40})-20':eval=frame[{prefix}o{i}]")
            prev = f"[{prefix}o{i}]"
    elif fx == "shapes":
        count = max(4, int(round(8 * scale)))
        for i in range(count):
            colour = _SHAPE_COLORS[i % len(_SHAPE_COLORS)]
            size = max(24, int(width * (0.05 + (i % 3) * 0.025)))
            x0 = (i * 173 + 53) % max(50, width - size)
            rise = (60 + (i % 4) * 30) * speed * height / 1920
            sway = (22 + (i % 3) * 12) * width / 1080
            phase = i * 1.9
            r = int(colour[0:2], 16)
            g = int(colour[2:4], 16)
            b = int(colour[4:6], 16)
            if i % 2 == 0:  # gola (circle)
                alpha = "if(lt(hypot(X-W/2,Y-H/2),W/2),96,0)"
            else:  # chaukor (square, kinare naram nahi -- halka alpha)
                alpha = "80"
            parts.append(
                f"color=c=black:s={size}x{size}:r={fps_g}:d={_g(dur)},"
                f"format=yuva420p,geq=r='{r}':g='{g}':b='{b}'"
                f":a='{alpha}'[{prefix}p{i}]")
            parts.append(
                f"{prev}[{prefix}p{i}]overlay="
                f"x='{_g(x0)}+{_g(sway)}*sin(t*{_g(1.6 * speed)}"
                f"+{_g(phase)})'"
                f":y='{height + 40}-mod(t*{_g(rise)}+{i * 197},"
                f"{height + 80})':eval=frame[{prefix}o{i}]")
            prev = f"[{prefix}o{i}]"
    else:
        return None
    parts.append(f"{prev}null[{out_label}]")
    return ";".join(parts)


def describe_animation(cfg: Optional[dict[str, Any]]) -> str:
    """Ek line Hinglish me: kya animation lagaya (decisions list)."""
    if not cfg:
        return "Animation: koi stamp nahi (purana static behaviour)"
    if not animation_enabled(cfg):
        return "Animation band rakha (user ne band kiya)"
    style_names = {"mazedaar": "Mazedaar", "professional":
                   "Professional", "shaant": "Shaant"}
    bits = [f"Animation {style_names.get(cfg['style'], cfg['style'])} "
            "style lagaya — photo zoom/pan, card entrance "
            "(bounce/pop/slide/flip), text animation, background "
            "particles aur animated transition"]
    if abs(float(cfg.get("speed", 1.0)) - 1.0) > 1e-6:
        bits.append(f"speed {cfg['speed']:g}x")
    if abs(float(cfg.get("intensity", 1.0)) - 1.0) > 1e-6:
        bits.append(f"intensity {cfg['intensity']:g}")
    for field, label in (("entrance", "entrance"),
                         ("photo_motion", "photo motion"),
                         ("text_animation", "text"),
                         ("background_fx", "background fx"),
                         ("transition_style", "transition")):
        if cfg.get(field) not in (None, "auto"):
            bits.append(f"{label}={cfg[field]}")
    return ", ".join(bits)
