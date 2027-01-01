"""Auto pro-editor: "bolkar edit" for people who do not know editing.

User uploads photos/videos and writes, in Hindi/Hinglish/English, what
video they want.  This service turns that into a renderer-ready timeline
with pro-editor decisions made automatically (hook first, pacing,
transitions, colour grade, text, captions, audio ducking/normalise,
Ken Burns / 3D parallax on photos, aspect-safe crop) plus a plain
"kya-kya kiya" explanation list.

Honesty rules
-------------
* Instruction understanding is an LLM planner only when an LLM is
  configured (structured JSON, validated, grounded in real asset ids);
  otherwise a deterministic Hinglish/English keyword+intent parser runs
  and the response labels the mode.  The parser's scope is documented in
  ``PARSER_SCOPE`` and returned to the caller.
* Storyline beats are grounded in the user's actual assets: shots from
  analysis rows, perception labels/OCR/transcript when they exist, file
  names otherwise.  Requested things that cannot be verified in the
  assets are reported in ``missing_requests`` -- footage is never
  invented.
* "3D" here is 3D *effect* animation (parallax depth zoom, perspective
  tilt, cube/page transitions, 3D-style text).  It is not 3D character
  generation; that needs an external video model (see Blender route in
  the API, honest 501 when Blender is absent).
"""

from __future__ import annotations

import math
import re
import shutil
import uuid
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.timeline import TIMELINE_SCHEMA, normalize_timeline, validate_timeline
from app.models import MediaAsset, MediaType, Project, Timeline, TimelineStatus, User
from app.models.analysis import TranscriptSegment, VideoShot
from app.models.perception import PerceptionEvent
from app.services import editing_rulebook as rb
from app.services.animation_service import (
    AnimationError, animated_transition, apply_animation,
    describe_animation, parse_animation_instruction,
    resolve_animation_config)
from app.services.background_service import (
    BackgroundError, apply_background, clean_background,
    describe_background, parse_background_instruction,
    resolve_background)

PARSER_SCOPE = (
    "LLM off: deterministic Hinglish/English parser samajhta hai duration, "
    "aspect (reel/youtube/square), mood, pace (tez/dheere), colour style, "
    "order cues (pehle/phir/aakhir me), quoted text/title, music mood, "
    "captions, speed, 3D keywords aur background (\"background neela "
    "karo\", \"gradient background\", \"background blur karo\", \"apna "
    "background lagao\"). Storyline phir bhi content-aware "
    "hai: perception detections/OCR/transcript segment ke hisaab se "
    "hook/climax/order tay hota hai (evidence na ho to chronological). "
    "Poori kahani ki samajh ke liye LLM configure karo "
    "(LLM_ENABLED=true + LLM_API_URL + LLM_MODEL) ya HF model "
    "(HF_MODEL_ID + HF_API_TOKEN)."
)

ASPECTS = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
}

_MOOD_WORDS = {
    "happy": ("khush", "khushi", "happy", "mazedaar", "funny", "fun", "hasna", "comedy", "खुश", "खुशी", "मज़ेदार"),
    "emotional": ("emotional", "dukhi", "sad", "rona", "dil", "भावुक"),
    "cinematic": ("cinematic", "film", "movie", "filmi", "सिनेमैटिक"),
    "motivational": ("motivational", "motivation", "prerna", "success", "jeet", "प्रेरणा"),
    "romantic": ("romantic", "pyaar", "love", "prem", "प्यार"),
    "kids": ("kids", "baccho", "bacche", "bacho", "cartoon", "kahani", "बच्चों", "कहानी"),
    "devotional": ("bhajan", "devotional", "bhakti", "mandir", "भजन", "भक्ति"),
    "business": ("business", "promo", "offer", "sale", "shop", "dukan", "दुकान", "ऑफर"),
    "travel": ("travel", "trip", "ghumne", "yatra", "safar", "यात्रा", "सफ़र"),
}
_COLOR_WORDS = {
    "vibrant": ("vibrant", "rang biranga", "rang-biranga", "colorful", "colourful", "tez rang"),
    "warm": ("warm", "garam rang", "sunset"),
    "cold": ("cold", "thanda rang", "blue tone"),
    "vintage": ("vintage", "purana", "retro", "old style"),
    "bw": ("black and white", "black & white", "kala safed", "b/w", "monochrome"),
    "cinematic": ("cinematic color", "film look", "teal"),
}
_COLOR_GRADES = {
    "vibrant": {"saturation": 1.35, "contrast": 1.08, "brightness": 0.02},
    "warm": {"saturation": 1.15, "temperature": "warm"},
    "cold": {"saturation": 1.05, "temperature": "cold"},
    "vintage": {"saturation": 0.75, "contrast": 0.95, "temperature": "warm"},
    "bw": {"saturation": 0.0, "contrast": 1.1},
    "cinematic": {"saturation": 0.92, "contrast": 1.12},
    "happy": {"saturation": 1.3, "brightness": 0.03, "contrast": 1.05},
    "kids": {"saturation": 1.4, "brightness": 0.04, "contrast": 1.05},
    "emotional": {"saturation": 0.9, "contrast": 1.05, "temperature": "warm"},
    "romantic": {"saturation": 1.1, "temperature": "warm", "brightness": 0.02},
    "motivational": {"saturation": 1.2, "contrast": 1.15},
    "business": {"saturation": 1.2, "contrast": 1.1, "brightness": 0.02},
    "travel": {"saturation": 1.3, "contrast": 1.08},
    "devotional": {"saturation": 1.15, "temperature": "warm"},
}
# Requested-thing lexicon: canonical -> words that may appear in the
# instruction / file names / perception labels / OCR / transcript.
_ENTITY_WORDS = {
    "monto": ("monto", "मोंटो"), "mithu": ("mithu", "मिट्ठू"),
    "gappu": ("gappu", "गप्पू"), "chinki": ("chinki", "चिंकी"),
    "hiran": ("hiran", "deer", "हिरन"), "jungle": ("jungle", "jangal", "forest", "जंगल"),
    "ghar": ("ghar", "home", "house", "घर"), "school": ("school", "स्कूल"),
    "birthday": ("birthday", "janamdin", "cake", "जन्मदिन"),
    "shaadi": ("shaadi", "wedding", "vivah", "शादी"),
    "khana": ("khana", "food", "recipe", "खाना"),
    "gaadi": ("gaadi", "car", "गाड़ी"), "ped": ("ped", "tree", "पेड़"),
    "nadi": ("nadi", "river", "talab", "नदी", "तालाब"),
    "pahad": ("pahad", "mountain", "पहाड़"), "beach": ("beach", "samundar", "sea", "समुद्र"),
    "dost": ("dost", "friend", "dosti", "दोस्त", "दोस्ती"),
    "product": ("product", "item", "samaan", "सामान"),
    "dukan": ("dukan", "shop", "store", "दुकान"),
    "hotel": ("hotel", "resort", "होटल"), "gym": ("gym", "fitness", "workout"),
    "baccha": ("baccha", "baby", "kid", "बच्चा"),
    "kutta": ("kutta", "dog", "कुत्ता"), "billi": ("billi", "cat", "बिल्ली"),
    "phool": ("phool", "flower", "फूल"), "baarish": ("baarish", "rain", "बारिश"),
}
_ORDER_CUES = ("pehle", "sabse pehle", "first", "phir", "uske baad", "then",
               "aakhir me", "aakhir mein", "akhir me", "finally", "last me",
               "last mein", "end me", "ant me")
_HINDI_NUMBERS = {"ek": 1, "do": 2, "teen": 3, "chaar": 4, "paanch": 5,
                  "chhe": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10,
                  "gyarah": 11, "barah": 12, "pandrah": 15, "bees": 20,
                  "tees": 30, "chaalis": 40, "pachaas": 50, "saath": 60,
                  "sath": 60, "sattar": 70, "assi": 80, "nabbe": 90,
                  "sau": 100}


class AutoEditorError(Exception):
    def __init__(self, status_code: int, detail: Any):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


# Negation: Hindi nahi/mat usually FOLLOW the thing ("music nahi
# chahiye", "captions mat lagao"); English no/not/bina precede it
# ("no music", "bina music").  "reel nahi youtube" negates reel only.
_NEG_AFTER = {"nahi", "nahin", "mat", "na", "नहीं", "मत"}
_NEG_BEFORE = {"no", "not", "never", "bina", "dont", "don't", "बिना"}
_CLAUSE_SPLIT = re.compile(r"[,;.\n]|\bpar\b|\blekin\b|\bbut\b")


def _word_pattern(word: str) -> str:
    """Word-boundary pattern: 'fun' must not match 'function', 'car'
    must not match 'card', 'sea' must not match 'season' (P2-6)."""
    parts = [re.escape(part) for part in word.split()]
    body = r"\s+".join(parts)
    return rf"(?<![a-z0-9\u0900-\u097f]){body}(?![a-z0-9\u0900-\u097f])"


def _is_negated(text: str, start: int, end: int) -> bool:
    # Clause containing the match (negation in another clause is not ours).
    clause_start = 0
    for m in _CLAUSE_SPLIT.finditer(text, 0, start):
        clause_start = m.end()
    clause_end_match = _CLAUSE_SPLIT.search(text, end)
    clause_end = clause_end_match.start() if clause_end_match else len(text)
    after_tokens = re.findall(r"[a-z']+|[\u0900-\u097f]+",
                              text[end:clause_end])[:3]
    if any(tok in _NEG_AFTER for tok in after_tokens):
        return True
    before_tokens = re.findall(r"[a-z']+|[\u0900-\u097f]+",
                               text[clause_start:start])
    if before_tokens and before_tokens[-1] in _NEG_BEFORE:
        return True
    return False


def _matches(text: str, words) -> list[tuple[int, str]]:
    """Non-negated word-boundary matches as (position, word)."""
    out: list[tuple[int, str]] = []
    for word in words:
        for m in re.finditer(_word_pattern(word), text):
            if not _is_negated(text, m.start(), m.end()):
                out.append((m.start(), word))
    return sorted(out)


def _contains(text: str, words) -> bool:
    return bool(_matches(text or "", words))


def _earliest(text: str, groups: dict) -> Optional[str]:
    """Group whose first non-negated mention comes first in the text
    (dict order used to win: 'sad kahani par happy ending' -> happy)."""
    best: Optional[tuple[int, str]] = None
    for name, words in groups.items():
        found = _matches(text, words)
        if found and (best is None or found[0][0] < best[0]):
            best = (found[0][0], name)
    return best[1] if best else None


def _indian_format(number: int) -> str:
    """1234567 -> '12,34,567' (Indian digit grouping)."""
    digits = str(number)
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    parts: list[str] = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def parse_instruction(instruction: str) -> dict[str, Any]:
    """Deterministic Hinglish/English intent parser (LLM-off fallback)."""
    raw = (instruction or "").strip()
    low = raw.lower()
    intent: dict[str, Any] = {
        "instruction": raw,
        "duration_seconds": None,
        "aspect_ratio": None,
        "mood": None,
        "pace": "normal",
        "color_style": None,
        "transition_style": None,
        "text_overlays": [],
        "title": None,
        "music_mood": None,
        "music_requested": False,
        "captions": False,
        "speed": None,
        "three_d": False,
        "beats": [],
        "requested_entities": [],
        "offer_text": None,
        "price_text": None,
        "cta_text": None,
        "background": parse_background_instruction(raw),
        "animation": parse_animation_instruction(raw),
        "parser_warnings": [],
    }
    # Duration: earliest valid mention wins (position order, not dict
    # order -- "bees second ... das second intro" is 20s, P2-6).
    duration_candidates: list[tuple[int, float]] = []
    unit_mult = {"second": 1, "seconds": 1, "sec": 1, "s": 1,
                 "minute": 60, "minutes": 60, "min": 60,
                 "ghanta": 3600, "ghante": 3600, "hour": 3600,
                 "hours": 3600, "hr": 3600}
    for m in re.finditer(
            r"(\d+(?:\.\d+)?)\s*(seconds?|sec|s|minutes?|min|ghanta|ghante|hours?|hr)\b",
            low):
        duration_candidates.append(
            (m.start(), float(m.group(1)) * unit_mult[m.group(2)]))
    for word, val in _HINDI_NUMBERS.items():
        for m in re.finditer(
                rf"\b{word}\s+(seconds?|sec|minutes?|min|ghanta|ghante|hours?)\b",
                low):
            duration_candidates.append(
                (m.start(), val * unit_mult[m.group(1)]))
    for m in re.finditer(r"\baadha\s+(minute|min|ghanta|ghante|hour)\b", low):
        duration_candidates.append(
            (m.start(), 0.5 * unit_mult[m.group(1)]))
    for _pos, seconds in sorted(duration_candidates):
        if seconds <= 0:
            continue
        if seconds > 3600:
            intent["parser_warnings"].append(
                f"duration {seconds:g}s bahut lamba hai, 3600s par cap kiya")
            seconds = 3600.0
        intent["duration_seconds"] = float(seconds)
        break
    intent["aspect_ratio"] = _earliest(low, {
        "9:16": ("9:16", "vertical", "reel", "reels", "shorts",
                 "short video", "khada"),
        "16:9": ("16:9", "horizontal", "youtube", "landscape", "chauda"),
        "1:1": ("1:1", "square", "chaukor"),
        "4:5": ("4:5",),
    })
    intent["mood"] = _earliest(low, _MOOD_WORDS)
    intent["color_style"] = _earliest(low, _COLOR_WORDS)
    pace = _earliest(low, {
        "fast": ("fast", "tez", "jaldi", "quick cuts", "energy"),
        "slow": ("slow", "dheere", "dhire", "aaram se", "calm", "shanti"),
    })
    if pace:
        intent["pace"] = pace
    if _contains(low, ("3d", "3-d", "three d", "parallax", "cube",
                       "animation", "एनिमेशन")):
        intent["three_d"] = True
        intent["transition_style"] = "cube_flip"
    elif _contains(low, ("smooth transition", "soft transition")):
        intent["transition_style"] = "dissolve"
    elif _contains(low, ("zoom transition", "zoom in")):
        intent["transition_style"] = "perspective_zoom"
    if _contains(low, ("subtitle", "subtitles", "caption", "captions",
                       "neeche text")):
        intent["captions"] = True
    if _contains(low, ("slow motion", "slow-motion", "slo mo")):
        intent["speed"] = 0.5
    elif _contains(low, ("fast forward", "speed up", "tez chalao")):
        intent["speed"] = 1.5
    if _contains(low, ("music", "gaana", "song", "background music",
                       "bgm", "संगीत", "गाना")):
        intent["music_requested"] = True
        intent["music_mood"] = intent["mood"] or "happy"
    quoted = re.findall(r"[\"“]([^\"”]{2,80})[\"”]|'([^']{2,80})'", raw)
    texts = [a or b for a, b in quoted]
    title_m = re.search(r"(?:title|heading|naam)\s*(?:likho|lagao|rakho|:)?\s*[\"']?([^\"',.]{2,60})", low)
    if title_m and _contains(low, ("title", "heading")):
        intent["title"] = title_m.group(1).strip().title()
    if texts:
        intent["text_overlays"] = texts
        if not intent["title"]:
            intent["title"] = texts[0]

    # Offer / price / CTA extraction (business ad): instruction ka offer
    # screen par aana chahiye, template placeholder nahi.
    offer_m = re.search(
        r"(\d{1,3})\s*%\s*(?:off|discount|chhoot|छूट)"
        r"(?:\s+(?:sirf\s+)?(?:is\s+hafte|aaj\s+hi|aaj|limited\s+time))?",
        low)
    if offer_m and not _is_negated(low, offer_m.start(), offer_m.end()):
        pct = int(offer_m.group(1))
        if pct > 100:
            intent["parser_warnings"].append(
                f"{pct}% off valid nahi hai (100% se zyada); offer "
                "screen par nahi lagaya")
        elif pct > 0:
            intent["offer_text"] = offer_m.group(0).strip().title().replace("Off", "OFF")
    elif _contains(low, ("buy one get one", "ek ke saath ek free", "bogo")):
        intent["offer_text"] = "Ek Ke Saath Ek FREE"
    # Price: full Indian-grouped amount, word-boundary currency so
    # "hours 500" is not "Rs 500" and ₹1,00,000 is not truncated.
    price_m = re.search(
        r"(?:₹|(?<![a-z])rs\.?(?![a-z])|(?<![a-z])inr(?![a-z])|"
        r"\bprice\b|\bdaam\b|\bkeemat\b)\s*(\d[\d,]*\d|\d)",
        low) or re.search(r"(\d[\d,]*\d|\d)\s*(?:rupees|rupaye|₹)", low)
    if price_m and not _is_negated(low, price_m.start(), price_m.end()):
        amount = int(price_m.group(1).replace(",", ""))
        if amount > 0:
            intent["price_text"] = f"Rs {_indian_format(amount)}"
    if _contains(low, ("whatsapp", "व्हाट्सएप")):
        intent["cta_text"] = "WhatsApp Par Order Karo"
    elif _contains(low, ("call karo", "call kar", "phone karo")):
        intent["cta_text"] = "Abhi Call Karo"
    elif _contains(low, ("order karo", "book karo", "booking")):
        intent["cta_text"] = "Abhi Order Karo"
    # Story beats: split on order cues / commas / 'aur phir'.
    beat_text = re.sub(r"\b(aur phir|phir|uske baad|then|aakhir me|aakhir mein|"
                       r"akhir me|finally|last me|last mein|end me|ant me|"
                       r"sabse pehle|pehle|first)\b", "|", low)
    beats = [b.strip(" ,.") for b in beat_text.split("|")]
    intent["beats"] = [b for b in beats if len(b) >= 4][:8]
    for canon, words in _ENTITY_WORDS.items():
        if _contains(low, words):
            intent["requested_entities"].append(canon)
    return intent


def validate_llm_plan(plan: Any, asset_ids: set[str],
                      asset_durations: Optional[dict[str, Optional[float]]] = None,
                      target_seconds: Optional[float] = None
                      ) -> Optional[dict[str, Any]]:
    """Validate an LLM plan: only real asset ids, sane numbers, else None.

    source_start/duration are checked against the real asset duration
    (a plan reading past EOF is rejected/clamped, audit P3-11) and the
    total is scaled to the requested target when it drifts >20%.
    """
    if not isinstance(plan, dict):
        return None
    clips = plan.get("clips")
    if not isinstance(clips, list) or not clips:
        return None
    clean: list[dict[str, Any]] = []
    for c in clips[:40]:
        if not isinstance(c, dict):
            return None
        aid = str(c.get("media_asset_id") or "")
        if aid not in asset_ids:
            return None  # hallucinated asset -> whole plan rejected
        try:
            dur = float(c.get("duration_seconds") or 3.0)
            start = float(c.get("source_start") or 0.0)
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(dur) and math.isfinite(start)) or dur <= 0 or start < 0:
            return None
        asset_dur = (asset_durations or {}).get(aid)
        if asset_dur:
            if start >= float(asset_dur):
                return None  # source_start EOF ke paar hai
            dur = min(dur, float(asset_dur) - start)
            if dur < 0.1:
                return None
        clean.append({
            "media_asset_id": aid,
            "source_start": start,
            "duration_seconds": min(dur, 30.0),
            "role": str(c.get("role") or "scene")[:40],
            "reason": str(c.get("reason") or "")[:300],
            "text_overlay": (str(c["text_overlay"])[:80]
                             if c.get("text_overlay") else None),
        })
    scaled = False
    if target_seconds and target_seconds > 0:
        total = sum(float(c["duration_seconds"]) for c in clean)
        if total > 0 and abs(total - target_seconds) / target_seconds > 0.2:
            factor = target_seconds / total
            for c in clean:
                c["duration_seconds"] = round(
                    max(0.1, float(c["duration_seconds"]) * factor), 3)
            scaled = True
    aspect = plan.get("aspect_ratio")
    return {
        "clips": clean,
        "scaled_to_target": scaled,
        "aspect_ratio": aspect if aspect in ASPECTS else None,
        "mood": str(plan.get("mood") or "")[:40] or None,
        "title": (str(plan["title"])[:80] if plan.get("title") else None),
    }


async def _hf_plan(prompt: str, asset_ids: set[str],
                   assets: Optional[list[dict]] = None,
                   target_seconds: Optional[float] = None) -> Optional[dict]:
    """Opt-in Hugging Face model planner (HF_MODEL_ID + HF_API_TOKEN).

    Calls the HF router's OpenAI-compatible chat completions with the
    configured model (e.g. Julmi45/AIVideoDirector-Model, a fine-tuned
    Llama-3.1-8B GGUF).  Any failure returns None so the deterministic
    content-aware parser takes over -- never a hard error, never a
    fabricated plan.  The token comes from env/secret config only.
    """
    if not (settings.HF_MODEL_ID and settings.HF_API_TOKEN):
        return None
    import json as _json

    import httpx

    try:
        async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
            resp = await client.post(
                settings.HF_API_URL,
                headers={"Authorization": f"Bearer {settings.HF_API_TOKEN}"},
                json={
                    "model": settings.HF_MODEL_ID,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.2,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
        start, end = content.find("{"), content.rfind("}")
        if start < 0 or end <= start:
            return None
        return validate_llm_plan(
            _json.loads(content[start:end + 1]), asset_ids,
            asset_durations={a["id"]: a.get("duration")
                             for a in (assets or [])},
            target_seconds=target_seconds)
    except Exception:
        return None


async def _llm_plan(instruction: str, assets: list[dict],
                    target_seconds: Optional[float] = None) -> Optional[dict]:
    llm_ready = bool(
        settings.LLM_ENABLED and settings.LLM_API_URL and settings.LLM_MODEL)
    hf_ready = bool(settings.HF_MODEL_ID and settings.HF_API_TOKEN)
    if not (llm_ready or hf_ready):
        return None
    prompt = (
        "You are a pro video editor. User instruction (Hindi/Hinglish/English): "
        f"{instruction!r}\nAvailable assets (ONLY these ids may be used): {assets}\n"
        "Return JSON: {\"clips\":[{\"media_asset_id\":...,\"source_start\":0,"
        "\"duration_seconds\":3,\"role\":\"hook|scene|climax|resolution\","
        "\"reason\":\"...\",\"text_overlay\":null}],\"aspect_ratio\":\"9:16\","
        "\"mood\":\"happy\",\"title\":null}. Hook first 3s strongest. "
        "Never invent assets or footage."
    )
    asset_ids = {a["id"] for a in assets}
    if llm_ready:
        from app.services.swarm_orchestrator import call_llm

        try:
            raw = await call_llm(prompt)
        except Exception:
            raw = None
        plan = validate_llm_plan(
            raw, asset_ids,
            asset_durations={a["id"]: a.get("duration") for a in assets},
            target_seconds=target_seconds)
        if plan is not None:
            return plan
    if hf_ready:
        return await _hf_plan(prompt, asset_ids, assets, target_seconds)
    return None


def resolve_blender() -> Optional[str]:
    """BLENDER_PATH if set (must exist + be executable), else PATH lookup."""
    import os
    configured = (settings.BLENDER_PATH or "").strip()
    if configured:
        return configured if os.access(configured, os.X_OK) else None
    return shutil.which("blender")


def blender_status() -> dict[str, Any]:
    path = resolve_blender()
    configured = bool((settings.BLENDER_PATH or "").strip())
    return {
        "available": bool(path),
        "path": path,
        "configured_via": "BLENDER_PATH" if configured else "PATH",
        "note": ("Blender headless available: real 3D scene render route ready."
                 if path else
                 "Blender is machine par nahi hai"
                 + (" (BLENDER_PATH set hai par executable nahi mila)."
                    if configured else ".")
                 + " Asal 3D scene render ke liye Blender install karke "
                   "BLENDER_PATH set karo ya PATH par rakho; tab tak "
                   "3D effect animation (parallax/perspective/cube) chalega."),
    }


async def _owned_project(db: AsyncSession, project_id: uuid.UUID, user: User) -> Project:
    project = (await db.execute(select(Project).where(
        Project.id == project_id, Project.user_id == user.id))).scalar_one_or_none()
    if not project:
        raise AutoEditorError(404, "Project not found")
    return project


async def build_auto_edit(
    db: AsyncSession, user: User, *, project_id: uuid.UUID,
    instruction: str, media_asset_ids: Optional[list[uuid.UUID]] = None,
    duration_seconds: Optional[float] = None,
    aspect_ratio: Optional[str] = None,
    template_slug: Optional[str] = None,
    background: Optional[dict[str, Any]] = None,
    background_scope: str = "all",
    background_slot: Optional[int] = None,
    background_asset_id: Optional[uuid.UUID] = None,
    animation: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Plan + persist a timeline version from instruction + user assets."""
    project = await _owned_project(db, project_id, user)
    q = select(MediaAsset).where(MediaAsset.project_id == project.id)
    if media_asset_ids:
        q = q.where(MediaAsset.id.in_(media_asset_ids))
    assets = list((await db.execute(q.order_by(MediaAsset.created_at))).scalars().all())
    if media_asset_ids and len(assets) != len(set(media_asset_ids)):
        raise AutoEditorError(404, "Kuch media assets is project me nahi mile")
    if media_asset_ids:
        order = {aid: i for i, aid in enumerate(media_asset_ids)}
        assets.sort(key=lambda a: order.get(a.id, len(order)))
    visual = [a for a in assets if a.media_type in (MediaType.VIDEO, MediaType.IMAGE)]
    audio_assets = [a for a in assets if a.media_type == MediaType.AUDIO]
    if not visual:
        raise AutoEditorError(
            422, "Pehle photo ya video upload karo, phir Video Banao dabao")

    intent = parse_instruction(instruction)
    # Background: panel/API se chuna hua jeet-ta hai, warna bolkar
    # manga hua ("background neela karo").  Har template par lagta
    # hai -- photo-card ka card rang bhi user background se badalta
    # hai.  Galat rang/file par saaf 422, chup-chaap ignore nahi.
    bg_warnings: list[str] = []
    try:
        bg_cfg = clean_background(background)
        if bg_cfg is None and intent.get("background"):
            bg_cfg = dict(intent["background"])
        if bg_cfg and bg_cfg.pop("needs_asset", False) \
                and background_asset_id is None \
                and not bg_cfg.get("media_asset_id"):
            bg_warnings.append(
                "\"Apna background\" manga gaya par background "
                "photo/video chuna nahi gaya; Background section me "
                "apni photo/video upload karke chuno, tab lagega. "
                "Abhi template ka default background rakha hai.")
            bg_cfg = None
        bg_cfg = await resolve_background(
            db, project.id, bg_cfg,
            background_asset_id=background_asset_id)
    except BackgroundError as exc:
        raise AutoEditorError(exc.status_code, exc.detail) from None
    # Animation: panel/API se chuna hua jeet-ta hai (OFF bhi),
    # warna bolkar manga hua ("animation tez karo"), warna
    # default ON mazedaar -- video sad/static na lage.
    try:
        anim_cfg = resolve_animation_config(animation, instruction)
    except AnimationError as exc:
        raise AutoEditorError(exc.status_code, exc.detail) from None
    if bg_cfg and bg_cfg["type"] == "media":
        # Background wali photo/video clip bhi na ban jaye.
        bg_asset_id = uuid.UUID(bg_cfg["media_asset_id"])
        if any(a.id == bg_asset_id for a in visual) \
                and len(visual) > 1:
            visual = [a for a in visual if a.id != bg_asset_id]
            bg_warnings.append(
                "Background wali photo/video ko clip nahi banaya "
                "(sirf background me lagi hai)")
    if duration_seconds:
        intent["duration_seconds"] = float(duration_seconds)
    if aspect_ratio:
        if aspect_ratio not in ASPECTS:
            raise AutoEditorError(422, f"aspect_ratio {sorted(ASPECTS)} me se chuno")
        intent["aspect_ratio"] = aspect_ratio
    template = None
    if template_slug:
        from app.services.template_catalog_service import get_catalog_template
        template = get_catalog_template(template_slug)
        if template is None:
            raise AutoEditorError(404, f"Template {template_slug!r} catalog me nahi hai")
        intent["aspect_ratio"] = intent["aspect_ratio"] or template["aspect_ratio"]
        intent["duration_seconds"] = intent["duration_seconds"] or template["duration_seconds"]
        intent["mood"] = intent["mood"] or template.get("mood")
        intent["three_d"] = intent["three_d"] or bool(template.get("three_d"))
        if template.get("three_d"):
            intent["transition_style"] = intent["transition_style"] or "cube_flip"

    genre = rb.genre_for(intent["mood"],
                         (template or {}).get("group"),
                         (template or {}).get("category"))
    genre_profile = rb.profile(genre)
    asset_ids = [a.id for a in visual]
    shots = list((await db.execute(select(VideoShot).where(
        VideoShot.media_asset_id.in_(asset_ids)).order_by(
        VideoShot.media_asset_id, VideoShot.shot_index))).scalars().all())
    events = list((await db.execute(select(PerceptionEvent).where(
        PerceptionEvent.project_id == project.id,
        PerceptionEvent.media_asset_id.in_(asset_ids)))).scalars().all())
    transcripts = list((await db.execute(select(TranscriptSegment).where(
        TranscriptSegment.media_asset_id.in_(asset_ids)).order_by(
        TranscriptSegment.start_time))).scalars().all())
    shots_by_asset: dict[uuid.UUID, list[VideoShot]] = {}
    for s in shots:
        shots_by_asset.setdefault(s.media_asset_id, []).append(s)
    labels_by_asset: dict[uuid.UUID, list[str]] = {}
    for e in events:
        labels_by_asset.setdefault(e.media_asset_id, []).append(
            f"{e.label} {e.text or ''}".lower())
    evidence_text = " ".join(
        [a.original_filename.lower() for a in visual]
        + [t for v in labels_by_asset.values() for t in v]
        + [t.text.lower() for t in transcripts])
    # Per-segment content evidence: perception events + transcript lines
    # that actually overlap the segment's source window.  This is what
    # makes storyline decisions content-aware even with the LLM off --
    # hook/climax/order come from what is IN the footage, not position.
    events_by_asset: dict[uuid.UUID, list[PerceptionEvent]] = {}
    for e in events:
        events_by_asset.setdefault(e.media_asset_id, []).append(e)
    transcripts_by_asset: dict[uuid.UUID, list[TranscriptSegment]] = {}
    for t in transcripts:
        transcripts_by_asset.setdefault(t.media_asset_id, []).append(t)

    def segment_evidence(asset_id: uuid.UUID, start: float, end: float) -> dict:
        objects: list[str] = []
        ocr: list[str] = []
        dialogue: list[str] = []
        max_conf = 0.0
        subject_area = 0.0
        for e in events_by_asset.get(asset_id, []):
            if e.end_time < start or e.start_time > end:
                continue
            if e.kind == "object_detection" and e.label:
                if e.label not in objects:
                    objects.append(e.label)
                max_conf = max(max_conf, float(e.confidence or 0.0))
                bbox = e.bbox or {}
                try:
                    subject_area = max(subject_area, (
                        float(bbox["x_max"]) - float(bbox["x_min"])) * (
                        float(bbox["y_max"]) - float(bbox["y_min"])))
                except (KeyError, TypeError, ValueError):
                    pass
            elif e.kind == "ocr_text" and e.text:
                ocr.append(e.text)
            elif e.kind in ("transcript", "dialogue") and e.text:
                dialogue.append(e.text)
        for t in transcripts_by_asset.get(asset_id, []):
            if t.end_time >= start and t.start_time <= end and t.text:
                if t.text not in dialogue:
                    dialogue.append(t.text)
        text = " ".join(objects + ocr + dialogue).lower()
        # Richness: how much verified story material this segment carries.
        richness = (
            min(len(objects), 4) * 0.4
            + (0.5 if ocr else 0.0)
            + (0.5 if dialogue else 0.0)
            + max_conf * 0.5
            + min(subject_area, 0.6)
        )
        return {"objects": objects, "ocr": ocr, "dialogue": dialogue,
                "text": text, "richness": round(richness, 3),
                "max_confidence": round(max_conf, 3)}

    # Candidate segments: real shots when analysed, else whole asset.
    segments: list[dict[str, Any]] = []
    for asset_index, a in enumerate(visual):
        asset_shots = shots_by_asset.get(a.id) or []
        if a.media_type == MediaType.VIDEO and asset_shots:
            for s in asset_shots:
                segments.append({
                    "asset": a, "asset_index": asset_index,
                    "source_start": float(s.start_time),
                    "source_end": float(s.end_time),
                    "confidence": float(s.confidence or 0.5),
                    "labels": " ".join(labels_by_asset.get(a.id, [])),
                    "evidence": segment_evidence(
                        a.id, float(s.start_time), float(s.end_time)),
                })
        else:
            dur = float(a.duration or 5.0) if a.media_type == MediaType.VIDEO else 5.0
            segments.append({
                "asset": a, "asset_index": asset_index,
                "source_start": 0.0, "source_end": dur,
                "confidence": 0.5,
                "labels": " ".join(labels_by_asset.get(a.id, [])),
                "evidence": segment_evidence(a.id, 0.0, dur),
            })

    def seg_score(seg: dict, beat: str = "") -> float:
        score = seg["confidence"] + seg["evidence"]["richness"] * 0.3
        hay = (f"{seg['asset'].original_filename.lower()} {seg['labels']} "
               f"{seg['evidence']['text']}")
        for canon in intent["requested_entities"]:
            if _contains(beat, _ENTITY_WORDS[canon]):
                if _contains(seg["evidence"]["text"], _ENTITY_WORDS[canon]):
                    score += 2.5  # verified in this segment's footage
                elif _contains(hay, _ENTITY_WORDS[canon]):
                    score += 1.0  # only filename/asset-level evidence
        for word in re.findall(r"[a-z]{4,}", beat):
            if _contains(seg["evidence"]["text"], (word,)):
                score += 0.4
            elif _contains(hay, (word,)):
                score += 0.2
        if seg["asset"].width and seg["asset"].height:
            want = intent["aspect_ratio"] or "9:16"
            w, h = ASPECTS[want]
            if (seg["asset"].width / seg["asset"].height - w / h) ** 2 < 0.05:
                score += 0.2
        return score

    def evidence_citation(seg: dict) -> str:
        ev = seg["evidence"]
        parts = []
        if ev["objects"]:
            parts.append("perception: " + ", ".join(ev["objects"][:4]))
        if ev["ocr"]:
            parts.append(f"OCR: {ev['ocr'][0][:40]!r}")
        if ev["dialogue"]:
            parts.append(f"dialogue: {ev['dialogue'][0][:40]!r}")
        return "; ".join(parts)

    has_evidence = any(
        seg["evidence"]["objects"] or seg["evidence"]["ocr"]
        or seg["evidence"]["dialogue"] for seg in segments)
    content_awareness = {
        "mode": ("content_aware" if has_evidence else
                 "filename_and_position_only"),
        "evidence_segments": sum(
            1 for seg in segments if seg["evidence"]["text"]),
        "objects_seen": sorted({
            o for seg in segments for o in seg["evidence"]["objects"]}),
        "ocr_lines": sum(len(seg["evidence"]["ocr"]) for seg in segments),
        "dialogue_lines": sum(
            len(seg["evidence"]["dialogue"]) for seg in segments),
        "note": (
            "Hook/climax/order perception+OCR+transcript evidence se tay "
            "hua (LLM off par bhi)."
            if has_evidence else
            "Perception/transcript evidence nahi hai, isliye kram "
            "chronological/positional hai. Content-aware storyline ke "
            "liye perception chalao (POST /projects/{id}/perception/run) "
            "aur transcription on karo."),
    }

    total_source = sum(max(s["source_end"] - s["source_start"], 0.5) for s in segments)
    target = intent["duration_seconds"] or min(30.0, max(8.0, total_source))
    target = max(3.0, min(float(target), 3600.0))
    speed = float(intent["speed"] or 1.0)
    # Timeline seconds the real footage can honestly fill at this speed.
    effective_total = total_source / speed
    # Long-form: a big target (or one covering most of the footage) must
    # use every segment once, in chronological storyline order -- the
    # short-form score picker capped at 40 clips and silently shrank a
    # 10-minute ask from 453s of footage.  Never repeat/invent to fill.
    long_form = target >= 120.0 or target > 0.6 * effective_total

    llm = None if long_form else await _llm_plan(instruction, [
        {"id": str(a.id), "filename": a.original_filename,
         "type": a.media_type.value, "duration": a.duration,
         "labels": labels_by_asset.get(a.id, [])[:10]} for a in visual],
        target_seconds=target)
    mode = "llm_planner" if llm else "deterministic_parser"
    decisions: list[dict[str, Any]] = []
    warnings: list[str] = list(intent.get("parser_warnings") or []) \
        + bg_warnings
    plan_clips: list[dict[str, Any]] = []

    if long_form:
        ordered = sorted(segments,
                           key=lambda seg: (seg["asset_index"], seg["source_start"]))
        seg_lens = [max(seg["source_end"] - seg["source_start"], 0.1)
                    for seg in ordered]
        climax_i = (round(0.75 * (len(ordered) - 1))
                    if len(ordered) > 2 else -1)
        if target >= effective_total:
            durations = [length / speed for length in seg_lens]
        else:
            # Proportional scale, compensating transition overlap so the
            # final duration lands on target (capped at full footage).
            k = target / total_source
            roles_lf = [("hook" if i == 0 else
                         "resolution" if i == len(ordered) - 1 else
                         "climax" if i == climax_i else "scene")
                        for i in range(len(ordered))]
            for _ in range(5):
                durs = [length * k for length in seg_lens]
                overlap, cursor_lf = 0.0, 0.0
                for i, d in enumerate(durs[:-1]):
                    trans = rb.transition_for(
                        i, len(durs), role=roles_lf[i],
                        next_role=roles_lf[i + 1], genre=genre,
                        explicit_style=intent["transition_style"],
                        timeline_time=cursor_lf)
                    tdur = min(float(trans["duration"]), 0.45 * d)
                    overlap += tdur
                    cursor_lf += d - tdur
                k = min((target + overlap) / total_source, 1.0 / speed)
            durations = [length * k for length in seg_lens]
        n = len(ordered)
        # Content-aware roles when perception/transcript evidence exists:
        # hook = strongest verified opening beat (moved first only when it
        # clearly beats the chronological opener), climax = richest
        # evidence segment in the latter half.  Without evidence this is
        # honestly positional (first / 75% / last), as before.
        hook_seg = None
        if has_evidence and n > 2:
            first_beat = (intent["beats"] or [instruction.lower()])[0]
            hook_ranked = sorted(
                ordered, key=lambda seg: seg_score(seg, first_beat),
                reverse=True)
            if (hook_ranked[0] is not ordered[0]
                    and seg_score(hook_ranked[0], first_beat)
                    > seg_score(ordered[0], first_beat) + 1.0):
                hook_seg = hook_ranked[0]
                ordered = [hook_seg] + [seg for seg in ordered
                                         if seg is not hook_seg]
                # Durations were computed per original position; recompute
                # proportionally for the new order from segment lengths.
                new_lens = [max(seg["source_end"] - seg["source_start"], 0.1)
                            for seg in ordered]
                if target >= effective_total:
                    durations = [length / speed for length in new_lens]
                else:
                    scale = sum(durations) / sum(new_lens)
                    durations = [length * scale for length in new_lens]
        climax_i = round(0.75 * (n - 1)) if n > 2 else -1
        if has_evidence and n > 2:
            latter = list(range(max(1, n // 2), n - 1)) or [climax_i]
            climax_i = max(
                latter,
                key=lambda i: ordered[i]["evidence"]["richness"]
                + seg_score(ordered[i], instruction.lower()) * 0.1)
        for i, (seg, dur) in enumerate(zip(ordered, durations)):
            role = ("hook" if i == 0 else
                    "resolution" if i == n - 1 else
                    "climax" if i == climax_i else "scene")
            citation = evidence_citation(seg)
            if role == "hook" and hook_seg is not None:
                reason = (f"Content-aware hook: sabse strong verified moment "
                          f"pehle rakha — {seg['asset'].original_filename}"
                          + (f" ({citation})" if citation else ""))
            elif role == "climax" and has_evidence:
                reason = (f"Content-aware climax: sabse zyada story evidence "
                          f"wala segment — {seg['asset'].original_filename}"
                          + (f" ({citation})" if citation else ""))
            else:
                reason = (f"Long-form chronological storyline: clip {i + 1}/{n} "
                           f"asli kram me — {seg['asset'].original_filename}"
                           + (f" ({citation})" if citation else ""))
            plan_clips.append({
                "asset": seg["asset"], "source_start": seg["source_start"],
                "source_end": seg["source_end"], "duration": dur,
                "role": role, "beat": None,
                "reason": reason,
                "text_overlay": None, "labels": seg["labels"],
            })
        decisions.append({"time": 0.0, "decision":
                          f"Long-form mode: {n} segment ek-ek baar, chronological "
                          f"storyline kram me (asset order, phir shot start)"
                          + ("; hook/climax content evidence se chuna"
                             if has_evidence else
                             "; evidence nahi hai isliye hook/climax positional hai")
                          + f"; total footage {total_source:.0f}s, target {target:.0f}s"
                          + (" — poori footage full length" if target >= effective_total
                             else " — har segment proportionally scale kiya")})
    elif llm:
        if llm["aspect_ratio"] and not aspect_ratio:
            intent["aspect_ratio"] = llm["aspect_ratio"]
        intent["mood"] = intent["mood"] or llm["mood"]
        intent["title"] = intent["title"] or llm["title"]
        by_id = {str(a.id): a for a in visual}
        for c in llm["clips"]:
            a = by_id[c["media_asset_id"]]
            plan_clips.append({
                "asset": a, "source_start": c["source_start"],
                "duration": c["duration_seconds"], "role": c["role"],
                "reason": c["reason"] or "LLM planner ne chuna",
                "text_overlay": c["text_overlay"], "labels": "",
            })
        decisions.append({"time": 0.0, "decision":
                          "LLM planner ne storyline plan banaya (asset ids validate hue)"})
    else:
        beats = intent["beats"] or [instruction.lower()]
        # Rulebook hook: 0-0.5 strongest visual, 0.5-1.5 context,
        # 1.5-3 promise (hard cuts), phir pacing-curve scenes
        # (rapid->settle->accelerate->held->snap).
        hook_durs = rb.hook_durations(target)
        remaining = max(0.0, target - sum(hook_durs))
        clip_len_genre = genre_profile["clip_len"] * (
            0.7 if intent["pace"] == "fast" else
            1.4 if intent["pace"] == "slow" else 1.0)
        n_scenes = (max(1, round(remaining / clip_len_genre))
                    if remaining > 0.5 else 0)
        n_scenes = min(n_scenes, 37)
        scene_durs = rb.pacing_durations(n_scenes, remaining, genre) \
            if n_scenes else []
        durations = hook_durs + scene_durs
        roles = ["hook", "context", "promise"][:len(hook_durs)]
        for i in range(n_scenes):
            roles.append(
                "resolution" if i == n_scenes - 1 and n_scenes > 1 else
                "climax" if i == n_scenes - 2 and n_scenes > 2 else "scene")
        used: set[int] = set()
        use_counts: dict[int, int] = {}
        reuse_offset: dict[int, float] = {}
        for i, (dur, role) in enumerate(zip(durations, roles)):
            beat = beats[min(i * len(beats) // max(len(durations), 1),
                             len(beats) - 1)]
            if i == 0:
                # Strongest visual first, beat order baad me.
                ranked = sorted(range(len(segments)),
                                key=lambda j: seg_score(
                                    segments[j], " ".join(beats)),
                                reverse=True)
            else:
                ranked = sorted(range(len(segments)),
                                key=lambda j: seg_score(segments[j], beat),
                                reverse=True)
            pick = next((j for j in ranked if j not in used),
                        min(ranked, key=lambda j: use_counts.get(j, 0)))
            if pick in used and "assets kam hain, kuch shot dobara use hue" \
                    not in warnings:
                warnings.append("assets kam hain, kuch shot dobara use hue")
            used.add(pick)
            use_counts[pick] = use_counts.get(pick, 0) + 1
            seg = segments[pick]
            # Reused segment aage se lo (variety + J-cut ke liye head
            # material), segment end ke andar clamp karke.
            offset = reuse_offset.get(pick, 0.0)
            src_start = min(seg["source_start"] + offset,
                            max(seg["source_start"],
                                seg["source_end"] - dur * speed))
            reuse_offset[pick] = offset + dur * speed
            plan_clips.append({
                "asset": seg["asset"], "source_start": src_start,
                "source_end": seg["source_end"], "duration": dur,
                "role": role, "beat": beat,
                "labels": seg["labels"],
                "reason": (f"{'Sabse strong visual pehle 0.5s (hook)' if i == 0 else 'Rulebook pacing/beat ke hisaab se chuna'}: "
                           f"{seg['asset'].original_filename}"
                           + (f" ({evidence_citation(seg)})"
                              if evidence_citation(seg) else "")),
                "text_overlay": None,
            })
        decisions.append({"time": 0.0, "decision":
                          f"Rulebook hook 0-0.5s strongest, 0.5-1.5s context, "
                          f"1.5-3s promise (hard cuts); pacing curve "
                          f"rapid->settle->accelerate->held->snap; genre {genre}, "
                          f"visual change har {genre_profile['visual_change_min']:g}-"
                          f"{genre_profile['visual_change_max']:g}s"})

    if template and template.get("photo_card") and segments:
        # Photo-card format exact hai: intro + photo 1..6, har slot
        # apni advertised duration par, upload kram me.  Generic
        # pacing plan slot se zyada clip banakar card tod deta tha
        # (aakhri clip bina card full-screen, intro gayab).
        ordered = sorted(segments, key=lambda seg: (
            seg["asset_index"], seg["source_start"]))
        slots = template["slots"]
        scale = target / float(template["duration_seconds"])
        plan_clips = []
        for i, slot in enumerate(slots):
            seg = ordered[i % len(ordered)]
            plan_clips.append({
                "asset": seg["asset"],
                "source_start": seg["source_start"],
                "source_end": seg["source_end"],
                # Intro line 2s, phir har photo barabar beat par.
                "duration": round(
                    target * 2.0 / 12.0 if i == 0
                    else target * 10.0 / 12.0 / (len(slots) - 1), 3),
                "role": slot["role"], "beat": None,
                "labels": seg["labels"],
                "reason": (f"Photo-card slot {i}: "
                           f"{slot['text_placeholder']} — "
                           f"{seg['asset'].original_filename}"),
                "text_overlay": None,
            })
        if len(ordered) < len(slots):
            warnings.append(
                f"photo-card ke {len(slots)} slot ke liye "
                f"{len(ordered)} photo hi mili; kuch photo dobara lagi")
        decisions.append({
            "time": 0.0,
            "decision": "Photo-card template: intro line + photo 1..6 "
                        "solid-colour card, beat par hard cut, "
                        "slot duration exact"})

    # Beat-synced cuts: only on audio the user uploaded, only when the
    # chosen template is a beat-sync format (ig-beat-sync).  Detection
    # failure is reported, never faked.
    beat_info = None
    if template and template.get("beat_sync") and audio_assets:
        import asyncio as _asyncio
        from pathlib import Path as _Path

        from app.services.beat_detection import (
            detect_beats, snap_boundaries_to_beats)
        from app.services.storage import get_storage_service

        audio_path = _Path(get_storage_service().get_path(
            audio_assets[0].storage_key))
        if audio_path.is_file():
            try:
                beat_info = await _asyncio.to_thread(
                    detect_beats, str(audio_path))
            except Exception as exc:
                warnings.append(f"beat detection fail: {exc}")
            if beat_info and beat_info.get("beats"):
                snapped, report = snap_boundaries_to_beats(
                    [float(pc["duration"]) for pc in plan_clips],
                    beat_info["beats"])
                for pc, new_dur in zip(plan_clips, snapped):
                    pc["duration"] = new_dur
                beat_info["snap_report"] = report
                decisions.append({
                    "time": 0.0,
                    "decision": f"Beat sync: uploaded audio me "
                                f"{beat_info['bpm']:g} BPM mila, "
                                f"{sum(1 for r in report if r['snapped'])}/"
                                f"{len(report)} cuts beat par snap, "
                                "hard cut rakhe"})
            elif beat_info:
                warnings.append("beat detection: "
                                + str(beat_info.get("reason")))
        else:
            warnings.append("audio file local storage me nahi mili; "
                            "beat sync skip")
    elif template and template.get("beat_sync") and not audio_assets:
        warnings.append(
            "beat-sync template hai par audio upload nahi hai; apna "
            "audio upload karo to cuts beat par snap honge (trending "
            "gaana app nahi lata -- copyright)")

    if intent["aspect_ratio"]:
        aspect = intent["aspect_ratio"]
    else:
        # Majority orientation wins; ek vertical asset poora video
        # 9:16 nahi banata (audit P3-11).
        votes = {"9:16": 0, "16:9": 0, "1:1": 0}
        for a in visual:
            if a.width and a.height:
                if a.height > a.width * 1.1:
                    votes["9:16"] += 1
                elif a.width > a.height * 1.1:
                    votes["16:9"] += 1
                else:
                    votes["1:1"] += 1
        aspect = max(votes, key=lambda k: votes[k]) if any(votes.values()) else "16:9"
    width, height = ASPECTS[aspect]
    grade = (_COLOR_GRADES.get(intent["color_style"] or intent["mood"] or "")
             or rb.color_mood(genre, intent["mood"])["grade"])
    clips: list[dict[str, Any]] = []
    graphics: list[dict[str, Any]] = []
    cursor = 0.0
    for i, pc in enumerate(plan_clips):
        a = pc["asset"]
        dur = float(pc["duration"])
        src_start = float(pc["source_start"])
        src_dur = dur * speed
        if pc.get("source_end") is not None:
            src_dur = min(src_dur, max(0.1, float(pc["source_end"]) - src_start))
            dur = src_dur / speed
        if a.media_type == MediaType.VIDEO and a.duration:
            src_start = min(src_start, max(0.0, float(a.duration) - 0.1))
            src_dur = min(src_dur, float(a.duration) - src_start)
            if src_dur < dur * speed - 0.01:
                dur = max(0.5, src_dur / speed)
        props: dict[str, Any] = {
            "role": pc["role"], "media_type": a.media_type.value,
            "auto_editor": {"reason": pc["reason"], "beat": pc.get("beat")},
        }
        if speed != 1.0:
            props["speed"] = speed
        if grade:
            props["color_grading"] = grade
        punch = rb.punch_in_for(i, genre=genre, role=pc["role"])
        if punch and a.media_type == MediaType.VIDEO:
            props["punch_in"] = punch
        ramp = rb.speed_ramp_for(pc["role"], genre) if speed == 1.0 else None
        if ramp and (not a.audio_codec or genre in ("kids", "energetic")):
            # Source span shrinks so ramp output == timeline duration:
            # out = src * sum(segment_fraction / segment_speed).
            factor = sum(f / v for f, v in zip(
                ramp["segments"], (ramp["start"], ramp["mid"], ramp["end"])))
            need = dur / factor
            avail = src_dur
            if pc.get("source_end") is not None:
                avail = min(avail, max(0.1, float(pc["source_end"]) - src_start))
            if avail >= need:
                src_dur = need
                props["speed_ramp"] = ramp
        if pc["role"] == "scene" and i % 2 == 0:
            props["broll"] = {"candidate": True,
                              **rb.broll_cadence(genre)}
        props["visual_change_deadline"] = round(
            cursor + genre_profile["visual_change_max"], 3)
        if template and template.get("photo_card") \
                and i < len(template["slots"]):
            # Numbered photo-card: slot colour/label render hota hai,
            # photo card me fit hoti hai, beat par hard cut.
            props["photo_card"] = template["slots"][i].get("photo_card")
            props.pop("punch_in", None)
        elif a.media_type == MediaType.IMAGE and template \
                and template.get("nested_zoom"):
            props["nested_zoom"] = {
                "inner_scale": 0.5, "levels": 5,
                "border_frac": 0.012, "seamless_loop": True}
            props.pop("punch_in", None)
        elif a.media_type == MediaType.IMAGE and not props.get("photo_card"):
            if intent["three_d"]:
                props["ken_burns"] = {
                    "zoom_start": 1.05, "zoom_end": 1.28, "mode": "parallax_3d",
                    "pan_x": "iw/2-(iw/zoom/2)+18*sin(on/12)",
                    "pan_y": "ih/2-(ih/zoom/2)+10*cos(on/15)",
                }
                props["effects"] = [{"type": "PARALLAX_3D", "intensity": 0.6}]
            else:
                props["ken_burns"] = {"zoom_start": 1.0,
                                     "zoom_end": 1.25 if punch else 1.15}
        elif intent["three_d"]:
            props["effects"] = [{"type": "PERSPECTIVE_TILT", "intensity": 0.5}]
        # Subject-aware crop centre from perception bbox when available.
        bbox_events = [e for e in events
                       if e.media_asset_id == a.id and e.bbox
                       and e.kind == "object_detection"]
        if bbox_events:
            def _bbox_score(e) -> float:
                b = e.bbox or {}
                try:
                    area = max(0.0, float(b["x_max"]) - float(b["x_min"])) * \
                        max(0.0, float(b["y_max"]) - float(b["y_min"]))
                except (KeyError, TypeError, ValueError):
                    return 0.0
                return area * (0.5 + float(e.confidence or 0.0))
            best_event = max(bbox_events, key=_bbox_score)
            bbox = best_event.bbox or {}
            try:
                cx = (float(bbox.get("x_min", 0.25))
                      + float(bbox.get("x_max", 0.75))) / 2
                cy = (float(bbox.get("y_min", 0.25))
                      + float(bbox.get("y_max", 0.75))) / 2
            except (TypeError, ValueError):
                cx, cy = 0.5, 0.5
            props["smart_crop"] = {
                "enabled": True,
                "center_x": max(0.1, min(0.9, cx)),
                "center_y": max(0.1, min(0.9, cy))}
        if i < len(plan_clips) - 1 and (
                props.get("photo_card") or props.get("nested_zoom")
                or (beat_info and beat_info.get("beats"))):
            # Photo-card par animated transition (zoom punch/whip
            # pan/cube) beat par; nested seamless loop aur beat-sync
            # hard cut hi rahenge.  Clip duration me tdur compensate
            # hota hai taaki slot start aur total exact rahe
            # (advertised duration na bigde).
            trans_anim = None
            if props.get("photo_card") and not (
                    beat_info and beat_info.get("beats")):
                trans_anim = animated_transition(
                    anim_cfg, i, dur,
                    float(plan_clips[i + 1]["duration"]))
                if trans_anim and a.media_type == MediaType.VIDEO \
                        and a.duration and src_start + src_dur \
                        + trans_anim["duration"] > float(a.duration):
                    trans_anim = None  # footage kam: hard cut sahi
            if trans_anim:
                tdur = float(trans_anim["duration"])
                dur = round(dur + tdur, 3)
                src_dur = round(src_dur + tdur * speed, 3)
                props["transition"] = trans_anim
            else:
                tdur = 0.0  # seamless loop / beat cut: hard cut
                # Explicit hard_cut prop: compiler chain mixed
                # none+fade ko bhi sahi chalata hai (audit P1-2).
                props["transition"] = {
                    "type": "hard_cut", "duration": 0.0,
                    "why": "seamless loop / beat cut"}
        elif i < len(plan_clips) - 1:
            nxt = plan_clips[i + 1]
            match = rb.match_cut_score(
                f"{a.original_filename} {pc.get('labels') or ''}",
                f"{nxt['asset'].original_filename} {nxt.get('labels') or ''}"
            ) >= 0.5 and pc["role"] not in ("hook", "context", "promise")
            trans = rb.transition_for(
                i, len(plan_clips), role=pc["role"], next_role=nxt["role"],
                genre=genre, explicit_style=intent["transition_style"],
                timeline_time=cursor, match_cut=match)
            tdur = min(float(trans["duration"]), 0.45 * dur,
                       0.45 * float(nxt["duration"]))
            props["transition"] = {**trans, "duration": round(tdur, 3)}
            # User ne Animation section me transition chuna ho to
            # wahi lage (auto par rulebook transition rehta hai,
            # jo pehle se animated hai).
            if anim_cfg.get("transition_style") not in (None, "auto"):
                trans_anim = animated_transition(
                    anim_cfg, i, dur, float(nxt["duration"]))
                if trans_anim:
                    tdur = float(trans_anim["duration"])
                    props["transition"] = trans_anim
                elif anim_cfg.get("transition_style") == "none":
                    tdur = 0.0
                    props["transition"] = {
                        "type": "hard_cut", "duration": 0.0,
                        "why": "animation transition band"}
        else:
            tdur = 0.0
        text = pc.get("text_overlay")
        if i == 0 and intent["title"]:
            text = text or intent["title"]
        elif intent["text_overlays"] and i < len(intent["text_overlays"]):
            text = text or intent["text_overlays"][i]
        if template and i < len(template["slots"]):
            slot = template["slots"][i]
            slot_text = slot.get("text_placeholder")
            # Instruction offer/price/CTA template placeholder ko haraata hai.
            if slot.get("slot_kind") == "offer_price" and (
                    intent.get("offer_text") or intent.get("price_text")):
                text = " - ".join(x for x in (intent.get("offer_text"),
                                               intent.get("price_text")) if x)
            elif slot.get("slot_kind") == "cta" and intent.get("cta_text"):
                text = intent["cta_text"]
            elif slot_text and template.get("photo_card"):
                # Photo-card slot text (intro line / Photo 1..6 /
                # offer / CTA) asal screen text hai, placeholder nahi.
                text = text or slot_text
            elif slot_text and not text:
                # Placeholder ("Company Naam") final video me nahi
                # jayega (audit P3-11); template_flow jaisa opt-in
                # yahan nahi hai, isliye warning dekar chhodo.
                warn = ("template placeholder text screen par nahi "
                        "lagaya (apna title/offer bolo to lagega)")
                if warn not in warnings:
                    warnings.append(warn)
        elif i == len(plan_clips) - 2 and intent.get("offer_text"):
            text = intent["offer_text"]
        elif i == len(plan_clips) - 1 and intent.get("cta_text"):
            text = intent["cta_text"]
        if text:
            tp = rb.text_plan(text, genre=genre, role=pc["role"],
                              calm=intent["pace"] == "slow")
            if tp.get("truncated"):
                # Poora text rakho, compiler wrap karega; kata hua
                # text chup-chaap ship nahi hoga (audit P2-8).
                warnings.append(
                    f"text lamba hai ({text!r}); poora rakha, chhote "
                    "font me wrap hoga")
                tp = {**tp, "text": text, "truncated": False}
            # Exact segment boundary: text ends where the next clip
            # starts (cursor + dur - tdur), not after the xfade.
            seg_start = round(cursor, 3)
            seg_end = round(cursor + dur - tdur, 3)
            graphics.append({
                "id": str(uuid.uuid4()),
                "layer_type": "lower_third" if i else "text",
                "content": tp["text"], "start_time": seg_start,
                "end_time": seg_end,
                "duration": round(seg_end - seg_start, 3),
                "font_size": (max(64, tp["font_size"])
                              if props.get("photo_card")
                              else tp["font_size"]),
                "font_color": "#FFFFFF", "font_family": "Arial",
                "position_x": 0.5,
                "position_y": (0.84 if props.get("photo_card")
                               else tp["position_y"]),
                "background_color": ("#000000AA"
                                     if i or props.get("photo_card")
                                     else None),
                "opacity": 1.0,
                "animation": tp["animation"],
                "text_style": "3d" if intent["three_d"] else "flat",
            })
            decisions.append({"time": round(cursor, 2),
                              "decision": f"Text lagaya: {text!r}"})
        clips.append({
            "id": str(uuid.uuid4()), "type": "video",
            "source": {"media_asset_id": str(a.id), "storage_key": a.storage_key},
            "source_start": round(src_start, 3),
            "source_end": round(src_start + src_dur, 3),
            "source_duration": round(src_dur, 3),
            "timeline_start": round(cursor, 3),
            "timeline_duration": round(dur, 3),
            "timeline_end": round(cursor + dur, 3),
            "sequence_order": i, "properties": props,
        })
        decisions.append({"time": round(cursor, 2), "decision":
                          f"{pc['role']}: {a.original_filename} "
                          f"{src_start:.1f}s se {dur:.1f}s — {pc['reason']}"})
        cursor += dur - tdur
    total_duration = clips[-1]["timeline_end"]
    if bg_cfg:
        try:
            applied = apply_background(
                clips, bg_cfg, scope=background_scope,
                slot_index=background_slot)
        except BackgroundError as exc:
            raise AutoEditorError(
                exc.status_code, exc.detail) from None
        decisions.append({"time": 0.0, "decision":
                          describe_background(bg_cfg)
                          + (f" — poori video ke {applied} clip par"
                             if background_scope == "all"
                             else f" — sirf slot {background_slot} par")
                          + "; main photo/video fit box me "
                            f"({bg_cfg['fg_scale']:g} size) background "
                            "ke upar hai, Background section se "
                            "rang/zoom/position/blur badal sakte ho"})
    # Animation stamp: har clip entrance/motion, har text layer
    # text animation.  Captions baad me judte hain, unpar halka
    # fade rehta hai (padhne me dikkat na ho).
    applied_anim = apply_animation(clips, graphics, anim_cfg)
    decisions.append({"time": 0.0, "decision":
                      describe_animation(anim_cfg)
                      + f" — {applied_anim} clip par, Animation "
                        "section se style/speed/intensity badal "
                        "sakte ho, band bhi kar sakte ho"})
    if target > effective_total + 0.5:
        short = target - effective_total
        msg = (f"Footage kam hai: {target:.0f}s ka video manga gaya par total "
               f"footage {total_source:.0f}s hi hai"
               + (f" (speed {speed:g}x par {effective_total:.0f}s banta hai)"
                  if speed != 1.0 else "")
               + f" — {short:.0f}s kam hai. Final video lagbhag "
               f"{total_duration:.0f}s ka hoga. {target:.0f}s ke liye aur "
               f"{short:.0f}s footage chahiye; footage repeat ya invent "
               "nahi kiya gaya.")
        warnings.append(msg)
        decisions.append({"time": 0.0, "decision": msg})

    if intent["captions"]:
        added = 0
        for clip, pc in zip(clips, plan_clips):
            # Speed-ramp clips: caption timing ramp ke hisaab se
            # approximate hai; exact mapping ke liye ramp integral
            # chahiye, isliye warning ke saath linear rakha.
            ramp = clip["properties"].get("speed_ramp")
            for t in transcripts:
                if t.media_asset_id != pc["asset"].id:
                    continue
                # Segment clip se pehle shuru hokar overlap kare to
                # bhi caption aaye (sirf start-inside nahi, P3-11);
                # visible hissa hi dikhao.
                vis_start = max(float(t.start_time), clip["source_start"])
                vis_end = min(float(t.end_time), clip["source_end"])
                if vis_end <= vis_start:
                    continue
                # Words in the visible fraction of the segment.
                seg_len = max(0.01, float(t.end_time) - float(t.start_time))
                words = (t.text or "").split()
                if not words:
                    continue
                w_from = int(len(words) * (vis_start - t.start_time) / seg_len)
                w_to = max(w_from + 1,
                           round(len(words) * (vis_end - t.start_time) / seg_len))
                visible_text = " ".join(words[w_from:w_to])
                span = max(0.3, (vis_end - vis_start) / speed)
                base = clip["timeline_start"] + \
                    (vis_start - clip["source_start"]) / speed
                trans = clip["properties"].get("transition") or {}
                seg_end = clip["timeline_end"] - float(
                    trans.get("duration") or 0.0)
                for chunk, off_start, off_end in rb.caption_chunk_spans(
                        visible_text, genre, span):
                    c_start = round(base + off_start, 3)
                    c_end = round(min(base + off_end, seg_end), 3)
                    if c_end <= c_start:
                        continue
                    graphics.append({
                        "id": str(uuid.uuid4()), "layer_type": "subtitle",
                        "content": chunk,
                        "start_time": c_start,
                        "end_time": c_end,
                        "duration": round(c_end - c_start, 3),
                        "font_size": 44 if genre == "kids" else 40,
                        "font_color": "#FFFFFF",
                        "font_family": "Arial", "position_x": 0.5,
                        "position_y": 0.9, "background_color": "#000000AA",
                        "opacity": 1.0, "text_style": "flat",
                        "animation": {"type": "pop", "duration": 0.2}
                        if genre == "kids" else
                        {"type": "fade", "duration": 0.3},
                    })
                    added += 1
            if ramp and added:
                warn = ("speed-ramp clip par caption timing linear "
                        "approximate hai")
                if warn not in warnings:
                    warnings.append(warn)
        if added:
            decisions.append({"time": 0.0, "decision": f"{added} caption lagaye (transcript se)"})
        else:
            warnings.append("captions mange gaye par transcript nahi hai "
                            "(transcription on karke analysis chalao)")

    tracks: list[dict[str, Any]] = [{
        "id": "video-1", "type": "video", "track_index": 0, "clips": clips}]
    # Rulebook audio: J-cut (agli awaaz ~0.5s pehle) / L-cut (pichli
    # awaaz carry), music duck ~14dB + swell gaps + silence-before-climax,
    # synthesized SFX (labelled) ek idea par ek.
    climax_clip = next((c for c in clips
                        if c["properties"].get("role") == "climax"), None)
    climax_time = climax_clip["timeline_start"] if climax_clip else None
    has_voice = any(pc["asset"].media_type == MediaType.VIDEO
                    and pc["asset"].audio_codec for pc in plan_clips)
    audio_plan = rb.audio_plan(genre, has_voice=has_voice,
                               total_seconds=total_duration,
                               climax_time=climax_time)
    audio_clips = []
    for idx, (clip, pc) in enumerate(zip(clips, plan_clips)):
        a = pc["asset"]
        if a.media_type == MediaType.VIDEO and a.audio_codec:
            src_start, src_end = clip["source_start"], clip["source_end"]
            tl_start, tl_dur = clip["timeline_start"], clip["timeline_duration"]
            jl_props: dict[str, Any] = {}
            if idx > 0:
                jl = rb.jl_cut_for(plan_clips[idx - 1]["role"], pc["role"],
                                   genre)
                if jl["kind"] == "j_cut":
                    lead = min(jl["offset_seconds"], tl_start, src_start)
                    if lead > 0.05:
                        src_start -= lead
                        tl_start -= lead
                        tl_dur += lead
                        jl_props["jl_cut_in"] = {**jl, "applied_seconds":
                                               round(lead, 3)}
            if idx < len(plan_clips) - 1:
                jl = rb.jl_cut_for(pc["role"], plan_clips[idx + 1]["role"],
                                   genre)
                if jl["kind"] == "l_cut":
                    room = (float(a.duration) - src_end) if a.duration else 0.0
                    carry = min(jl["offset_seconds"], max(0.0, room))
                    if carry > 0.05:
                        src_end += carry
                        tl_dur += carry
                        jl_props["jl_cut_out"] = {**jl, "applied_seconds":
                                               round(carry, 3)}
            audio_clips.append({
                "id": str(uuid.uuid4()), "type": "audio",
                "source": {"media_asset_id": str(a.id), "storage_key": a.storage_key},
                "source_start": round(src_start, 3),
                "source_end": round(src_end, 3),
                "source_duration": round(src_end - src_start, 3),
                "timeline_start": round(tl_start, 3),
                "timeline_duration": round(tl_dur, 3),
                "timeline_end": round(tl_start + tl_dur, 3),
                "sequence_order": clip["sequence_order"],
                "properties": {"role": "primary", "volume": 1.0,
                               "fade_in": 0.1, "fade_out": 0.2,
                               **jl_props,
                               **({"speed": speed} if speed != 1.0 else {})},
            })
    music_info: dict[str, Any] = {"requested": bool(intent["music_requested"]),
                                  "source": None}
    if audio_assets:
        m = audio_assets[0]
        # Rulebook duck/swell/drop envelope (timeline-absolute points);
        # looped segments get it shifted to clip-local time because the
        # render compiler evaluates envelope points per clip.
        voice_spans = [(c["timeline_start"], c["timeline_end"])
                       for c in audio_clips]
        envelope = rb.music_volume_envelope(audio_plan, total_duration,
                                            voice_spans)

        def _local_envelope(offset: float, span: float) -> list[dict[str, float]]:
            gain = envelope[0]["gain"] if envelope else 0.45
            for pt in envelope:
                if pt["time"] <= offset:
                    gain = pt["gain"]
            pts = [{"time": 0.0, "gain": gain}]
            pts += [{"time": round(pt["time"] - offset, 3), "gain": pt["gain"]}
                    for pt in envelope if offset < pt["time"] < offset + span]
            pts.append({"time": round(span, 3), "gain": pts[-1]["gain"]})
            return pts

        # Loop a short uploaded track to fill the timeline (the render
        # compiler rejects source ranges beyond the asset duration).
        track_len = float(m.duration or total_duration)
        if track_len <= 0:
            track_len = total_duration
        cursor_music = 0.0
        loop_i = 0
        while cursor_music < total_duration - 0.01 and loop_i < 1000:
            seg_len = min(track_len, total_duration - cursor_music)
            audio_clips.append({
                "id": str(uuid.uuid4()), "type": "audio",
                "source": {"media_asset_id": str(m.id),
                           "storage_key": m.storage_key},
                "source_start": 0.0, "source_end": round(seg_len, 3),
                "source_duration": round(seg_len, 3),
                "timeline_start": round(cursor_music, 3),
                "timeline_duration": round(seg_len, 3),
                "timeline_end": round(cursor_music + seg_len, 3),
                "sequence_order": 99 + loop_i,
                "properties": {"role": "background_music", "volume": 1.0,
                               "fade_in": 0.5 if loop_i == 0 else 0.0,
                               # Har loop par fade_out = awaaz dip;
                               # sirf aakhri segment par (P3-11).
                               "fade_out": (1.0 if cursor_music + seg_len
                                            >= total_duration - 0.01
                                            else 0.0),
                               "volume_envelope": _local_envelope(
                                   cursor_music, seg_len),
                               "duck_db": audio_plan["duck_db"],
                               "music_bpm_range": audio_plan["music_bpm_range"]},
            })
            cursor_music += seg_len
            loop_i += 1
        if cursor_music < total_duration - 0.01:
            warnings.append(
                f"music track bahut chhota hai ({track_len:g}s); "
                f"{cursor_music:g}s ke baad music nahi hoga "
                "(loop cap) -- lamba track upload karo")
        music_info.update({"source": "uploaded", "filename": m.original_filename,
                           "loops": loop_i})
        decisions.append({"time": 0.0, "decision":
                          f"Background music {m.original_filename} awaaz ke neeche "
                          f"~{audio_plan['duck_db']:g}dB duck, gaps me swell, "
                          f"tempo {audio_plan['music_bpm_range'][0]}-"
                          f"{audio_plan['music_bpm_range'][1]} BPM genre ke hisaab se"
                          + (f", {loop_i} baar loop karke" if loop_i > 1 else "")})
    elif intent["music_requested"]:
        # Built-in royalty-free synthesized bed (generated tones, clearly
        # labelled) so a music request works without an upload; the
        # rulebook envelope still ducks it under voice.
        voice_spans = [(c["timeline_start"], c["timeline_end"])
                       for c in audio_clips]
        envelope = rb.music_volume_envelope(audio_plan, total_duration,
                                            voice_spans)
        try:
            from app.services.music_bed_service import ensure_music_bed_asset

            bed = await ensure_music_bed_asset(
                db, project_id=project.id,
                mood=intent["music_mood"] or intent["mood"],
                duration_seconds=total_duration)
            audio_clips.append({
                "id": str(uuid.uuid4()), "type": "audio",
                "source": {"media_asset_id": str(bed.id),
                           "storage_key": bed.storage_key},
                "source_start": 0.0,
                "source_end": round(total_duration, 3),
                "source_duration": round(total_duration, 3),
                "timeline_start": 0.0,
                "timeline_duration": round(total_duration, 3),
                "timeline_end": round(total_duration, 3),
                "sequence_order": 99,
                "properties": {"role": "background_music", "volume": 1.0,
                               "fade_in": 0.5, "fade_out": 1.0,
                               "volume_envelope": envelope,
                               "duck_db": audio_plan["duck_db"],
                               "music_bpm_range": audio_plan["music_bpm_range"],
                               "synthesized": True,
                               "music_bed_mood": intent["music_mood"] or intent["mood"]},
            })
            music_info.update({
                "source": "synthesized_bed",
                "mood": intent["music_mood"] or intent["mood"] or "happy",
                "filename": bed.original_filename,
                "synthesized": True, "royalty_free": True,
            })
            decisions.append({"time": 0.0, "decision":
                              "Music upload nahi tha, isliye built-in "
                              "royalty-free synthesized music bed lagaya "
                              f"({music_info['mood']} mood, generated tones — "
                              "asal gaana nahi hai; apna music upload karoge "
                              "to wo lagega), awaaz ke neeche "
                              f"~{audio_plan['duck_db']:g}dB duck karke"})
        except Exception as exc:
            warnings.append(
                "music manga gaya par koi audio file upload nahi hai aur "
                f"synthesized bed bhi nahi ban paya ({exc}); music file "
                "upload karo to lag jayega")
    # Synthesized SFX cues -> real labelled audio assets/clips.
    sfx_cues = rb.sfx_plan(
        [c["timeline_start"] for c in clips[1:]],
        text_times=[g["start_time"] for g in graphics
                    if g["layer_type"] in ("text", "lower_third")],
        reveal_time=climax_time, genre=genre,
        total_seconds=total_duration)
    if sfx_cues:
        from app.services.sfx_assets import (
            ensure_synth_sfx_assets, sfx_timeline_clips,
        )
        sfx_assets = await ensure_synth_sfx_assets(
            db, project.id, [c["kind"] for c in sfx_cues])
        sfx_clips = sfx_timeline_clips(sfx_cues, sfx_assets)
        audio_clips.extend(sfx_clips)
        if len(sfx_clips) < len(sfx_cues):
            warnings.append("kuch synthesized SFX storage me nahi likhe "
                            "gaye; wo cues timeline me nahi lage")
        decisions.append({"time": 0.0, "decision":
                          f"{len(sfx_clips)} synthesized SFX lagaye "
                          "(numpy se bane, labelled; library SFX nahi) — "
                          "whoosh cut se pehle, impact reveal par, pop text par"})
    if audio_plan["silence_before_climax"]:
        decisions.append({"time": audio_plan["silence_before_climax"]["start"],
                          "decision": "Climax se pehle music drop/silence "
                                      "— reveal bada lagega"})
    cover_frame = rb.cover_frame_plan(clips, intent["title"])
    if cover_frame:
        decisions.append({"time": cover_frame["timestamp_seconds"],
                          "decision": f"Cover frame plan: peak moment "
                                      f"{cover_frame['timestamp_seconds']}s "
                                      "(plan hai, thumbnail render alag se hoga)"
                                      + (f", hook text {cover_frame['hook_text']!r}"
                                         if cover_frame["hook_text"] else "")})
    if audio_clips:
        tracks.append({"id": "audio-1", "type": "audio", "track_index": 1,
                       "clips": audio_clips})

    missing: list[dict[str, Any]] = []
    generic_labels = sorted({
        o for seg in segments for o in seg["evidence"]["objects"]})
    for canon in intent["requested_entities"]:
        if not _contains(evidence_text, _ENTITY_WORDS[canon]):
            guidance = (
                f"'{canon}' saaf dikhai/sunai dene wala 3-5 second ka shot "
                "upload karo (subject frame me bada aur roshni me ho), phir "
                "perception chalakar dobara Video Banao dabao — shot apne "
                "aap sahi beat par lag jayega.")
            if not has_evidence:
                guidance += (
                    " Abhi perception/transcript evidence hi nahi hai: pehle "
                    "POST /projects/{id}/perception/run chalao (YOLO ONNX "
                    "route) aur TRANSCRIPTION_ENABLED=true karo, ho sakta "
                    "hai shot pehle se footage me ho.")
            elif generic_labels:
                guidance += (
                    f" Perception ko generic label mile hain {generic_labels} "
                    "— agar inme se koi asal me "
                    f"'{canon}' hai to PERCEPTION_LABEL_MAP me map karo, "
                    f'jaise PERCEPTION_LABEL_MAP="{generic_labels[0]}={canon.title()}" '
                    "(ye tumhara declared rename hai, custom training nahi).")
            missing.append({
                "requested": canon,
                "status": "not_verified_in_assets",
                "note": (f"'{canon}' instruction me manga gaya par upload assets me "
                         "verify nahi hua (perception/OCR/transcript/filename me "
                         "nahi mila). Shot invent nahi kiya."),
                "guidance": guidance,
                "suggested_shot": f"{canon} ka 3-5s clear shot",
            })
    decisions.extend([
        {"time": 0.0, "decision": f"Size {aspect} ({width}x{height}) rakha"},
        {"time": 0.0, "decision": f"Pace {intent['pace']}, genre {genre}, transitions rulebook se (hook hard cut, climax zoom, end fade)"},
        {"time": 0.0, "decision": (
            "Awaaz normalize (loudnorm) on" if audio_clips else
            "Audio track nahi hai; silent AAC track lagega, "
            "loudnorm lagu nahi")},
    ])
    if grade:
        decisions.append({"time": 0.0, "decision":
                          f"Colour grade {intent['color_style'] or intent['mood']} lagaya"})
    if intent["three_d"]:
        decisions.append({"time": 0.0, "decision":
                          "3D effect animation: parallax/perspective + cube transition "
                          "+ 3D text (ye 3D character generation nahi hai)"})

    timeline_json: dict[str, Any] = {
        "version": 1, "schema": TIMELINE_SCHEMA,
        "resolution_width": width, "resolution_height": height,
        "aspect_ratio": aspect,
        "duration": round(total_duration, 3),
        "total_duration": round(total_duration, 3),
        "tracks": tracks, "graphics_layers": graphics,
        "audio_settings": {"master_volume": 1.0, "normalize": True,
                           "ducking": True, "duck_db": audio_plan["duck_db"],
                           "music_bpm_range": audio_plan["music_bpm_range"],
                           "silence_before_climax":
                           audio_plan["silence_before_climax"]},
        "metadata": {"director": {
            "mode": f"auto_pro_editor:{mode}",
            "instruction": instruction,
            "intent": {k: v for k, v in intent.items() if k != "instruction"},
            "template_slug": template_slug,
            "background": bg_cfg,
            "background_scope": background_scope if bg_cfg else None,
            "animation": anim_cfg,
            "long_form": long_form,
            "target_seconds": target,
            "total_source_seconds": round(total_source, 3),
            "genre": genre, "rulebook": rb.rulebook_summary(genre),
            "audio_plan": audio_plan, "sfx_cues": sfx_cues,
            "cover_frame": cover_frame,
            "decisions": decisions, "missing_requests": missing,
            "content_awareness": content_awareness,
            "music": music_info,
        }},
    }
    if grade:
        timeline_json["color_settings"] = grade
    timeline_json = normalize_timeline(timeline_json)
    errors = validate_timeline(timeline_json)
    if errors:
        raise AutoEditorError(422, {"message": "Generated timeline is invalid",
                                    "errors": errors})
    version = int((await db.execute(
        select(func.max(Timeline.version_number))
        .where(Timeline.project_id == project.id))).scalar() or 0) + 1
    timeline = Timeline(
        project_id=project.id, version_number=version,
        timeline_json=timeline_json,
        total_duration=float(timeline_json["total_duration"]),
        status=TimelineStatus.DRAFT)
    db.add(timeline)
    await db.commit()
    await db.refresh(timeline)
    return {
        "project_id": str(project.id),
        "timeline_id": str(timeline.id),
        "version_number": version,
        "mode": mode,
        "parser_scope": None if llm else PARSER_SCOPE,
        "llm": settings.llm_config_status(),
        "hf_model": settings.hf_config_status(),
        "content_awareness": content_awareness,
        "music": music_info,
        "intent": intent,
        "aspect_ratio": aspect,
        "duration_seconds": round(total_duration, 3),
        "decisions": decisions,
        "explanations": [d["decision"] for d in decisions],
        "missing_requests": missing,
        "warnings": warnings,
        "template_slug": template_slug,
        "background": bg_cfg,
        "animation": anim_cfg,
        "genre": genre, "audio_plan": audio_plan,
        "sfx_cues": sfx_cues, "cover_frame": cover_frame,
        "timeline": timeline_json,
    }
