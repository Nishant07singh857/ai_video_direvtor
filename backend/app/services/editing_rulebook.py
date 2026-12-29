"""Pro editing rulebook: decision rules with parameters (not decoration).

Har rule ek *decision* hai jo timeline/export ko badalta hai: hook ki
timing, pacing curve, transition choice, J/L audio offset, SFX placement,
music ducking/BPM, text animation, punch-in zoom, speed ramp, colour
mood, cover frame, B-roll cadence, match cut, silence-before-climax aur
captions.  Parameters yahan ek jagah hain taaki auto pro-editor aur
templates dono wahi rulebook follow karein; wajah + sources
``docs/EDITING_RULEBOOK.md`` me hain.

Honesty: ye parameters pro practice ke heuristics hain (research summary
2026-12-23, user order par) — koi platform guarantee nahi.  SFX yahan
numpy se *synthesized* hote hain aur har jagah labelled hain
(``synthesized: True``); ye library/recorded SFX nahi hain.
"""

from __future__ import annotations

import io
import wave
from typing import Any, Optional

# ---------------------------------------------------------------- genres
# clip_len: target seconds per visual beat; visual_change_max: isse lamba
# ek hi visual nahi rukna chahiye (kids 3-5s); bpm: music tempo range;
# duck_db: voice ke neeche music kitna dabe; text_words: ek screen par
# kitne shabd; caption_words: ek caption chunk me kitne shabd.
GENRE_PROFILES: dict[str, dict[str, Any]] = {
    "kids": {
        "clip_len": 3.5, "visual_change_max": 5.0, "visual_change_min": 3.0,
        "bpm": (110, 130), "duck_db": 14.0, "text_words": 4,
        "text_font_size": 84, "caption_words": 4,
        "color": {"saturation": 1.4, "brightness": 0.04, "contrast": 1.05},
        "transitions": ("hard_cut", "zoom_in", "circle_open", "hard_cut"),
        "sfx_density": "high", "punch_in": True,
    },
    "business": {
        "clip_len": 2.8, "visual_change_max": 4.0, "visual_change_min": 2.0,
        "bpm": (110, 125), "duck_db": 14.0, "text_words": 5,
        "text_font_size": 72, "caption_words": 6,
        "color": {"saturation": 1.2, "contrast": 1.1, "brightness": 0.02},
        "transitions": ("hard_cut", "slide_left", "wipe_left", "hard_cut"),
        "sfx_density": "medium", "punch_in": True,
    },
    "travel": {
        "clip_len": 5.0, "visual_change_max": 7.0, "visual_change_min": 3.5,
        "bpm": (80, 105), "duck_db": 12.0, "text_words": 5,
        "text_font_size": 56, "caption_words": 7,
        "color": {"saturation": 1.3, "contrast": 1.08},
        "transitions": ("dissolve", "fade", "perspective_zoom", "dissolve"),
        "sfx_density": "low", "punch_in": False,
    },
    "calm": {  # emotional / romantic / devotional
        "clip_len": 5.5, "visual_change_max": 8.0, "visual_change_min": 4.0,
        "bpm": (70, 95), "duck_db": 14.0, "text_words": 6,
        "text_font_size": 52, "caption_words": 7,
        "color": {"saturation": 0.95, "contrast": 1.05, "temperature": "warm"},
        "transitions": ("fade", "dissolve", "fade", "dissolve"),
        "sfx_density": "low", "punch_in": False,
    },
    "energetic": {  # motivational / happy / sports
        "clip_len": 2.5, "visual_change_max": 4.0, "visual_change_min": 1.8,
        "bpm": (115, 130), "duck_db": 14.0, "text_words": 4,
        "text_font_size": 76, "caption_words": 5,
        "color": {"saturation": 1.3, "contrast": 1.12, "brightness": 0.02},
        "transitions": ("hard_cut", "zoom_in", "slide_left", "hard_cut"),
        "sfx_density": "high", "punch_in": True,
    },
    "general": {
        "clip_len": 4.0, "visual_change_max": 6.0, "visual_change_min": 2.5,
        "bpm": (90, 115), "duck_db": 14.0, "text_words": 6,
        "text_font_size": 60, "caption_words": 6,
        "color": {"saturation": 1.15, "contrast": 1.08},
        "transitions": ("hard_cut", "dissolve", "hard_cut", "fade"),
        "sfx_density": "medium", "punch_in": True,
    },
}

_MOOD_GENRE = {
    "kids": "kids", "business": "business", "travel": "travel",
    "emotional": "calm", "romantic": "calm", "devotional": "calm",
    "motivational": "energetic", "happy": "energetic",
    "cinematic": "general",
}
_GROUP_GENRE = {
    "business": "business", "marketing": "business", "travel": "travel",
    "3d_animation": "kids",
}

# Rule parameters (single source of truth; docs mirror these numbers).
HOOK_PHASES = (  # (end_second, phase, wajah)
    (0.5, "strongest_visual", "0-0.5s sabse strong visual — scroll rukta hai"),
    (1.5, "context", "0.5-1.5s context — kya/kahan samajh aata hai"),
    (3.0, "promise", "1.5-3s promise — aage kya milega, dekhne ki wajah"),
)
J_CUT_LEAD = 0.5        # next scene ki awaaz ~0.5s pehle (audio leads)
L_CUT_CARRY = 0.5       # pichli awaaz ~0.5s naye visual par carry
CUT_BEFORE_MOTION_END = 0.15  # motion complete hone se pehle cut
DOWNBEAT_NUDGE_MAX = 0.12     # cut ko downbeat par sirf itna nudge karo
WHOOSH_PEAK_BEFORE_CUT = 0.1  # whoosh ka peak cut se 0.1s pehle
RISER_SECONDS = 1.2           # riser reveal par khatm hota hai
SFX_MIN_GAP = 0.8             # ek idea par ek SFX; isse paas do nahi
SILENCE_BEFORE_CLIMAX = 0.4   # climax se pehle music drop/silence
TEXT_POP_SECONDS = 0.25       # punchline text pop 0.2-0.3s
TEXT_FADE_SECONDS = 0.5       # calm text fade
ZOOM_TRANSITION = {"from": 1.0, "to": 1.3, "frames": 10}  # 100->130%, 8-12f
SPEED_RAMP = {"start": 0.5, "mid": 3.0, "end": 0.7}        # 0.5->2-4x->0.7
PUNCH_IN = {"from": 1.0, "to": 1.18, "seconds": 0.35}


def genre_for(mood: Optional[str] = None, group: Optional[str] = None,
              category: Optional[str] = None) -> str:
    if category and "kids" in category:
        return "kids"
    if mood and mood in _MOOD_GENRE:
        return _MOOD_GENRE[mood]
    if group and group in _GROUP_GENRE:
        return _GROUP_GENRE[group]
    return "general"


def profile(genre: str) -> dict[str, Any]:
    return GENRE_PROFILES.get(genre, GENRE_PROFILES["general"])


# ------------------------------------------------------------------- hook
def hook_plan(total_seconds: float) -> list[dict[str, Any]]:
    """0-0.5 strongest / 0.5-1.5 context / 1.5-3 promise (scaled if short)."""
    total = max(0.3, float(total_seconds))
    scale = min(1.0, total / 3.0) if total < 6.0 else 1.0
    phases, start = [], 0.0
    for end, phase, why in HOOK_PHASES:
        phases.append({"phase": phase, "start": round(start, 3),
                       "end": round(end * scale, 3),
                       "duration": round(end * scale - start, 3),
                       "transition": "hard_cut", "why": why})
        start = end * scale
    return phases


def hook_durations(total_seconds: float) -> list[float]:
    return [p["duration"] for p in hook_plan(total_seconds)]


# ----------------------------------------------------------------- pacing
def pacing_weights(n_clips: int) -> list[float]:
    """Rapid -> settle -> accelerate -> held -> snap curve (relative)."""
    if n_clips <= 0:
        return []
    if n_clips == 1:
        return [1.0]
    weights = []
    for i in range(n_clips):
        x = i / (n_clips - 1)  # 0..1 across the video
        if x < 0.15:
            w = 0.55            # rapid open
        elif x < 0.45:
            w = 1.15            # settle (story samajh aaye)
        elif x < 0.72:
            w = 0.75            # accelerate toward climax
        elif x < 0.9:
            w = 1.35            # held beat (climax saans le)
        else:
            w = 0.6             # snap ending / CTA
        weights.append(w)
    return weights


def pacing_durations(n_clips: int, total_seconds: float,
                     genre: str = "general",
                     pace: Optional[str] = None) -> list[float]:
    """Pacing-curve durations summing to total, visual-change capped.

    ``pace`` actually shapes the curve (audit P2-5: template pace was
    advertised but never used): fast exaggerates rapid-open/held
    contrast, slow flattens toward equal held shots.
    """
    if n_clips <= 0:
        return []
    total = max(0.3, float(total_seconds))
    weights = pacing_weights(n_clips)
    if pace == "fast":
        weights = [w ** 1.6 for w in weights]
    elif pace == "slow":
        weights = [w ** 0.35 for w in weights]
    elif pace not in (None, "normal"):
        raise ValueError(f"unknown pace {pace!r}")
    cap = profile(genre)["visual_change_max"]
    # Cap only binds when enough clips exist to fill total under the cap;
    # footage/total honesty wins over the cap (never invent clips here).
    durations = [total * w / sum(weights) for w in weights]
    if total / n_clips <= cap:
        for _ in range(8):
            over = [i for i, d in enumerate(durations) if d > cap]
            if not over:
                break
            excess = sum(durations[i] - cap for i in over)
            for i in over:
                durations[i] = cap
            room = [i for i in range(n_clips) if durations[i] < cap]
            if not room:
                break
            share = excess / len(room)
            for i in room:
                durations[i] += share
    # Exact total after rounding drift.
    durations[-1] += total - sum(durations)
    return [round(d, 3) for d in durations]


# ------------------------------------------------------------- transitions
def transition_for(index: int, n_clips: int, *, role: str = "scene",
                   next_role: str = "scene", genre: str = "general",
                   explicit_style: Optional[str] = None,
                   timeline_time: float = 0.0,
                   match_cut: bool = False,
                   fps: float = 30.0) -> dict[str, Any]:
    """Kab kaunsi transition — decision + wajah.

    Pehle 3s hard cuts (hook momentum); reveal/climax par zoom
    (100->130%, ~10 frames); match cut hard; resolution fade; calm/travel
    dissolve; business slide/wipe; kids zoom/circle; user ki explicit
    style hook ke baad jeet-ti hai.
    """
    def out(ttype: str, dur: float, why: str, **extra: Any) -> dict[str, Any]:
        return {"type": ttype, "duration": round(dur, 3), "why": why, **extra}

    if timeline_time < 3.0 and index < 3:
        return out("hard_cut", 1.0 / fps,
                   "Hook ke pehle 3s hard cut — momentum, koi soft dissolve nahi")
    if match_cut:
        return out("hard_cut", 1.0 / fps,
                   "Match cut — same shape/motion par hard cut, aankh follow karti hai")
    if explicit_style:
        # Advertised/user-chosen style must actually appear in the
        # slots (audit P2-5: 94 dissolve templates had 3 dissolve
        # slots).  Hook hard cuts above still win for momentum.
        dur = {"hard_cut": 1.0 / fps, "dissolve": 0.5, "fade": 0.5,
               "zoom_in": ZOOM_TRANSITION["frames"] / fps,
               "perspective_zoom": 0.4, "cube_flip": 0.4,
               "page_turn": 0.4, "circle_open": 0.4,
               "slide_left": 0.35, "wipe_left": 0.35}.get(explicit_style, 0.4)
        return out(explicit_style, dur,
                   "Template/user ki chuni hui transition style")
    if next_role == "climax":  # zoom INTO the reveal, not out of it
        return out("zoom_in", ZOOM_TRANSITION["frames"] / fps,
                   "Reveal/climax zoom transition 100->130% ~10 frames",
                   zoom=dict(ZOOM_TRANSITION))
    if next_role == "resolution" or index == n_clips - 2:
        return out("fade", 0.5, "Resolution/end fade — kahani band hoti hai")
    palette = profile(genre)["transitions"]
    ttype = palette[index % len(palette)]
    dur = {"hard_cut": 1.0 / fps, "dissolve": 0.5, "fade": 0.5,
           "zoom_in": ZOOM_TRANSITION["frames"] / fps,
           "circle_open": 0.4, "slide_left": 0.35, "wipe_left": 0.35}.get(ttype, 0.4)
    why = {
        "kids": "Kids: visual change tez, zoom/circle maza deta hai",
        "business": "Business: slide/wipe product/offer ko aage dhakelta hai",
        "travel": "Travel: dissolve/fade jagah ka mood jodta hai",
        "calm": "Calm/emotional: soft fade, jhatka nahi",
        "energetic": "Energetic: hard cut + zoom, beat par energy",
    }.get(genre, "Genre palette se transition")
    return out(ttype, dur, why)


# ------------------------------------------------------------ cut timing
def adjust_cut_point(cut: float, *, motion_end: Optional[float] = None,
                     downbeats: Optional[list[float]] = None) -> dict[str, Any]:
    """Cut before motion completes; downbeat par halka nudge (har beat nahi)."""
    original, reasons = float(cut), []
    if motion_end is not None and cut >= motion_end - CUT_BEFORE_MOTION_END:
        cut = max(0.0, motion_end - CUT_BEFORE_MOTION_END)
        reasons.append("motion complete hone se pehle cut (energy carry)")
    if downbeats:
        nearest = min(downbeats, key=lambda b: abs(b - cut))
        if abs(nearest - cut) <= DOWNBEAT_NUDGE_MAX:
            cut = nearest
            reasons.append("cut downbeat par nudge (sirf paas wala beat)")
    return {"cut": round(cut, 3), "original": round(original, 3),
            "reasons": reasons}


def match_cut_score(labels_a: str, labels_b: str) -> float:
    """Shared subject/shape words => match-cut candidate (0..1)."""
    a = {w for w in labels_a.lower().split() if len(w) >= 3}
    b = {w for w in labels_b.lower().split() if len(w) >= 3}
    if not a or not b:
        return 0.0
    return round(len(a & b) / min(len(a), len(b)), 3)


# ------------------------------------------------------------------- audio
def duck_gain(duck_db: float = 14.0) -> float:
    """-14dB under voice => linear gain ~0.20."""
    return round(10 ** (-abs(duck_db) / 20.0), 4)


def audio_plan(genre: str = "general", *, has_voice: bool = True,
               total_seconds: float = 0.0,
               climax_time: Optional[float] = None) -> dict[str, Any]:
    p = profile(genre)
    bpm = p["bpm"]
    plan: dict[str, Any] = {
        "music_bpm_range": list(bpm),
        "music_bpm_pick": round((bpm[0] + bpm[1]) / 2),
        "duck_db": p["duck_db"] if has_voice else 0.0,
        "music_gain_under_voice": duck_gain(p["duck_db"]) if has_voice else 0.5,
        "music_gain_in_gaps": 0.45,   # swell jab voice nahi hai
        "j_cut_lead_seconds": J_CUT_LEAD,
        "l_cut_carry_seconds": L_CUT_CARRY,
        "silence_before_climax": None,
        "why": ("Music voice ke neeche ~14dB duck, gaps me swell, "
                "climax se pehle drop — reveal bada lagta hai"),
    }
    if climax_time is not None and climax_time > SILENCE_BEFORE_CLIMAX:
        plan["silence_before_climax"] = {
            "start": round(climax_time - SILENCE_BEFORE_CLIMAX, 3),
            "end": round(climax_time, 3),
            "music_gain": 0.02,
        }
    if total_seconds:
        plan["total_seconds"] = round(float(total_seconds), 3)
    return plan


def music_volume_envelope(plan: dict[str, Any], total_seconds: float,
                          voice_spans: Optional[list[tuple[float, float]]] = None
                          ) -> list[dict[str, float]]:
    """Piecewise music gain: duck under voice, swell gaps, drop pre-climax."""
    under = float(plan["music_gain_under_voice"])
    gap = float(plan["music_gain_in_gaps"])
    # Merge overlapping / near-touching voice spans (transition gaps
    # are not music-swell gaps).
    merged: list[list[float]] = []
    for start, end in sorted(voice_spans or []):
        if merged and start - merged[-1][1] < 0.6:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([float(start), float(end)])
    points = [{"time": 0.0, "gain": gap}]
    for start, end in merged:
        points.append({"time": round(max(0.0, start - 0.15), 3), "gain": under})
        points.append({"time": round(min(total_seconds, end + 0.3), 3),
                       "gain": gap})
    silence = plan.get("silence_before_climax")
    if silence:
        points.append({"time": silence["start"], "gain": silence["music_gain"]})
        points.append({"time": silence["end"], "gain": gap})
    points.append({"time": round(float(total_seconds), 3), "gain": gap})
    # Later point wins at the same instant; keep sorted + deduped.
    dedup: dict[float, float] = {}
    for pt in points:
        dedup[pt["time"]] = pt["gain"]
    return [{"time": t, "gain": g} for t, g in sorted(dedup.items())]


def jl_cut_for(role: str, next_role: str, genre: str = "general") -> dict[str, Any]:
    """Dialogue/scene change => J-cut; emotional/resolution => L-cut."""
    if next_role == "resolution" or genre in ("calm", "travel"):
        return {"kind": "l_cut", "offset_seconds": L_CUT_CARRY,
                "why": "L-cut: pichli awaaz naye visual par carry, emotion jodta hai"}
    return {"kind": "j_cut", "offset_seconds": J_CUT_LEAD,
            "why": "J-cut: agli awaaz ~0.5s pehle, viewer aage khinchta hai"}


# --------------------------------------------------------------------- SFX
SFX_KINDS = ("whoosh", "impact", "pop", "riser")
SFX_DURATIONS = {"whoosh": 0.45, "impact": 0.6, "pop": 0.18, "riser": RISER_SECONDS}


def sfx_plan(cut_times: list[float], *, text_times: Optional[list[float]] = None,
             reveal_time: Optional[float] = None, genre: str = "general",
             total_seconds: float = 0.0) -> list[dict[str, Any]]:
    """Ek idea par ek SFX. Whoosh peak cut se 0.1s pehle, impact reveal
    par, pop text par, riser reveal par khatm."""
    density = profile(genre)["sfx_density"]
    cues: list[dict[str, Any]] = []
    if reveal_time is not None and reveal_time > 0.3:
        cues.append({"kind": "riser",
                     "start": round(max(0.0, reveal_time - RISER_SECONDS), 3),
                     "peak_time": round(reveal_time, 3),
                     "why": "Riser reveal par khatm — tension release"})
        cues.append({"kind": "impact", "start": round(reveal_time, 3),
                     "peak_time": round(reveal_time, 3),
                     "why": "Impact reveal par — bada pal mehsoos hota hai"})
    for t in text_times or []:
        cues.append({"kind": "pop", "start": round(t, 3),
                     "peak_time": round(t + 0.03, 3),
                     "why": "Pop text ke saath — aankh text par jaati hai"})
    if density != "low":
        step = 1 if density == "high" else 2
        for t in list(cut_times)[::step]:
            if t <= 0.2:
                continue
            peak = t - WHOOSH_PEAK_BEFORE_CUT
            cues.append({"kind": "whoosh",
                         "start": round(max(0.0, peak - 0.3), 3),
                         "peak_time": round(peak, 3),
                         "why": "Whoosh peak cut se 0.1s pehle — cut mehsoos hota hai"})
    # One SFX per idea: drop cues too close to a stronger earlier cue.
    priority = {"impact": 0, "riser": 1, "pop": 2, "whoosh": 3}
    kept: list[dict[str, Any]] = []
    for cue in sorted(cues, key=lambda c: (priority[c["kind"]], c["start"])):
        clash = any(abs(cue["peak_time"] - k["peak_time"]) < SFX_MIN_GAP
                    and not (cue["kind"] == "riser" and k["kind"] == "impact")
                    for k in kept)
        if clash:
            continue
        if total_seconds and cue["start"] >= total_seconds:
            continue
        cue = dict(cue)
        cue["duration"] = SFX_DURATIONS[cue["kind"]]
        cue["synthesized"] = True
        cue["source"] = "numpy_synth"
        kept.append(cue)
    return sorted(kept, key=lambda c: c["start"])


def synthesize_sfx(kind: str, sample_rate: int = 48000) -> Any:
    """Numpy-synthesized SFX (labelled synthesized; not a library sound)."""
    import numpy as np

    if kind not in SFX_KINDS:
        raise ValueError(f"unknown synthesized SFX kind: {kind!r}")
    dur = SFX_DURATIONS[kind]
    n = int(dur * sample_rate)
    t = np.arange(n) / sample_rate
    rng = np.random.default_rng(7)  # deterministic
    if kind == "whoosh":
        noise = rng.standard_normal(n)
        # Sweeping lowpass (moving-average width shrinks) + swell envelope
        # whose peak sits 0.3s in, so placement peak = start+0.3.
        ramp: Any = 220 * (1 - np.arange(n) / n) + 4
        widths = np.maximum(2, ramp.astype(int))
        csum = np.concatenate(([0.0], np.cumsum(noise)))
        lo = np.maximum(0, np.arange(n) - widths)
        out = (csum[np.arange(n) + 1] - csum[lo]) / (np.arange(n) + 1 - lo)
        peak_at = 0.3 / dur
        env = np.exp(-((np.linspace(0, 1, n) - peak_at) ** 2) / 0.045)
        sig = out * env * 2.4
    elif kind == "impact":
        freq = 130 * np.exp(-t * 6) + 38
        phase = 2 * np.pi * np.cumsum(freq) / sample_rate
        sig = np.sin(phase) * np.exp(-t * 7)
        sig += rng.standard_normal(n) * np.exp(-t * 30) * 0.35
    elif kind == "pop":
        freq = 520 + 420 * (1 - np.exp(-t * 40))
        phase = 2 * np.pi * np.cumsum(freq) / sample_rate
        sig = np.sin(phase) * np.exp(-t * 22)
    else:  # riser
        freq = 180 * (2 ** (t / dur * 2.6))
        phase = 2 * np.pi * np.cumsum(freq) / sample_rate
        env = (t / dur) ** 1.6
        sig = (np.sin(phase) * 0.7
               + rng.standard_normal(n) * 0.12) * env
    peak = float(np.max(np.abs(sig))) or 1.0
    return (sig / peak * 0.8).astype(np.float32)


def sfx_wav_bytes(kind: str, sample_rate: int = 48000) -> bytes:
    """16-bit mono WAV bytes of a synthesized SFX cue."""
    import numpy as np

    samples = synthesize_sfx(kind, sample_rate)
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return buf.getvalue()


# -------------------------------------------------------------------- text
def text_plan(text: str, *, genre: str = "general", role: str = "scene",
              calm: bool = False) -> dict[str, Any]:
    """Punchline pop 0.25s, calm fade 0.5s; kids 2-4 bade shabd."""
    p = profile(genre)
    words = (text or "").split()
    max_words = int(p["text_words"])
    shown = " ".join(words[:max_words]) if words else text
    punchline = role in ("hook", "climax") or genre in ("kids", "business",
                                                       "energetic")
    if calm or genre in ("calm", "travel"):
        anim, anim_dur = "fade", TEXT_FADE_SECONDS
    elif punchline:
        anim, anim_dur = "pop", TEXT_POP_SECONDS
    else:
        anim, anim_dur = "fade", TEXT_FADE_SECONDS
    return {
        "text": shown,
        "full_text": text,
        "omitted_words": words[max_words:],
        "truncated": len(words) > max_words,
        "font_size": int(p["text_font_size"]) if role == "hook"
        else max(40, int(p["text_font_size"]) - 12),
        "animation": {"type": anim, "duration": anim_dur},
        "position_y": 0.16 if role == "hook" else 0.82,
        "why": ("Kids/punchline: 2-4 bade shabd, pop animation"
                if anim == "pop" else "Calm: soft fade, padhne ka waqt"),
    }


def caption_chunk_spans(text: str, genre: str = "general",
                        span_seconds: float = 0.0) -> list[tuple[str, float, float]]:
    """Caption chunks with (text, start_offset, end_offset) in seconds.

    Chunk time is proportional to chunk length (words/chars), not an
    equal split -- a 1-word chunk does not need a 6-word chunk's time
    (audit P3-11).
    """
    chunks = caption_chunks(text, genre)
    if not chunks or span_seconds <= 0:
        return [(c, 0.0, 0.0) for c in chunks]
    weights = [max(1, len(c)) for c in chunks]
    total_w = sum(weights)
    out, cursor = [], 0.0
    for chunk, w in zip(chunks, weights):
        dur = span_seconds * w / total_w
        out.append((chunk, round(cursor, 3), round(cursor + dur, 3)))
        cursor += dur
    return out


def caption_chunks(text: str, genre: str = "general") -> list[str]:
    """Captions chhote chunks me — ek saath poori line nahi."""
    max_words = int(profile(genre)["caption_words"])
    words = (text or "").split()
    return [" ".join(words[i:i + max_words])
            for i in range(0, len(words), max_words)] or []


# ------------------------------------------------------- zoom/speed/b-roll
def punch_in_for(index: int, *, genre: str = "general",
                 role: str = "scene") -> Optional[dict[str, Any]]:
    """Kids/energetic visual change par punch-in zoom (static shot mare nahi)."""
    if role == "hook":
        return {"from": 1.0, "to": 1.25, "seconds": 0.5,
                "why": "Hook punch-in — pehle pal me energy"}
    if not profile(genre)["punch_in"]:
        return None
    if index % 2 == 1 or role == "climax":
        return {**PUNCH_IN, "why": "Punch-in zoom — visual change mehsoos ho"}
    return None


def speed_ramp_for(role: str, genre: str = "general") -> Optional[dict[str, Any]]:
    """Climax/reveal action par 0.5 -> 3x -> 0.7 ramp; dialogue par nahi."""
    if role != "climax" or genre in ("calm", "business"):
        return None
    return {**SPEED_RAMP, "segments": [0.3, 0.4, 0.3],
            "why": "Speed ramp: slow shuru, beech me tez, end held — impact"}


def broll_cadence(genre: str = "general") -> dict[str, Any]:
    """B-roll / visual-change cadence seconds."""
    p = profile(genre)
    return {"every_seconds": [p["visual_change_min"], p["visual_change_max"]],
            "why": "Itne seconds me visual badlo warna retention girta hai"}


def color_mood(genre: str = "general",
               mood: Optional[str] = None) -> dict[str, Any]:
    grade = dict(profile(genre)["color"])
    return {"genre": genre, "mood": mood, "grade": grade,
            "why": {"kids": "Kids: rang-biranga, bright — khushi",
                    "business": "Business: saaf, tez contrast — bharosa",
                    "travel": "Travel: saturated aasmaan/hariyali",
                    "calm": "Calm: warm, halka saturation — sukoon",
                    "energetic": "Energetic: punch contrast"}.get(
                        genre, "General: halka saaf grade")}


def cover_frame_plan(clips: list[dict[str, Any]],
                     title: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Cover = peak moment (climax, warna hook), 2-3 shabd hook text."""
    if not clips:
        return None
    pick = next((c for c in clips
                 if (c.get("properties") or {}).get("role") == "climax"),
                clips[0])
    start = float(pick.get("timeline_start") or 0.0)
    dur = float(pick.get("timeline_duration") or 1.0)
    words = (title or "").split()[:3]
    return {
        "clip_id": pick.get("id"),
        "media_asset_id": (pick.get("source") or {}).get("media_asset_id"),
        "timestamp_seconds": round(start + min(0.4, dur / 2), 3),
        "source_timestamp_seconds": round(
            float(pick.get("source_start") or 0.0) + min(0.4, dur / 2), 3),
        "hook_text": " ".join(words) or None,
        "why": "Cover peak moment se, 2-3 bade shabd — click ki wajah",
    }


def rulebook_summary(genre: str = "general") -> dict[str, Any]:
    """Timeline metadata me jaane wala compact rulebook record."""
    p = profile(genre)
    return {
        "version": 1, "genre": genre,
        "hook_phases": hook_plan(30.0),
        "pacing": "rapid->settle->accelerate->held->snap",
        "visual_change_seconds": [p["visual_change_min"],
                                  p["visual_change_max"]],
        "music_bpm_range": list(p["bpm"]), "duck_db": p["duck_db"],
        "j_cut_lead_seconds": J_CUT_LEAD,
        "l_cut_carry_seconds": L_CUT_CARRY,
        "sfx": {"kinds": list(SFX_KINDS), "synthesized": True,
                "source": "numpy_synth", "one_per_idea_min_gap": SFX_MIN_GAP},
        "text_pop_seconds": TEXT_POP_SECONDS,
        "text_fade_seconds": TEXT_FADE_SECONDS,
        "zoom_transition": dict(ZOOM_TRANSITION),
        "speed_ramp": dict(SPEED_RAMP),
        "docs": "docs/EDITING_RULEBOOK.md",
    }
