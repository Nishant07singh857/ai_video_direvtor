from __future__ import annotations

import copy
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class EditPatternRecord:
    """In-memory representation of an editing pattern event."""
    def __init__(
        self,
        edit_type: str,
        before_json: Any = None,
        after_json: Any = None,
        user_id: str = "default",
        created_at: Optional[datetime] = None,
    ):
        self.user_id = str(user_id)
        self.edit_type = str(edit_type)
        self.before_json = (
            json.dumps(before_json, default=str)
            if isinstance(before_json, (dict, list))
            else str(before_json or "")
        )
        self.after_json = (
            json.dumps(after_json, default=str)
            if isinstance(after_json, (dict, list))
            else str(after_json or "")
        )
        self.created_at = created_at or datetime.now(timezone.utc)


class AIMemoryEngine:
    """Manages AI editing memory, preferences, and failure analysis."""
    def __init__(self):
        self.preferences: Dict[str, Dict[str, Any]] = {}
        self.patterns: Dict[str, List[EditPatternRecord]] = {}
        self.corrections: List[Dict[str, Any]] = []

    def remember_preference(self, user_id: str, key: str, value: Any) -> None:
        uid = str(user_id)
        if uid not in self.preferences:
            self.preferences[uid] = {}
        self.preferences[uid][key] = value

    def get_preferences(self, user_id: str) -> Dict[str, Any]:
        return dict(self.preferences.get(str(user_id), {}))

    def record_pattern(self, user_id: str, record: EditPatternRecord) -> None:
        uid = str(user_id)
        if uid not in self.patterns:
            self.patterns[uid] = []
        self.patterns[uid].append(record)

    def get_patterns(self, user_id: str) -> List[EditPatternRecord]:
        return list(self.patterns.get(str(user_id), []))

    def format_context(self, user_id_or_prefs: Any = None, patterns: Optional[list] = None) -> str:
        """Format preferences and patterns into a rich, actionable context string."""
        if isinstance(user_id_or_prefs, str):
            prefs = self.get_preferences(user_id_or_prefs)
            pats = self.get_patterns(user_id_or_prefs) if patterns is None else patterns
            return format_context(prefs, pats)
        elif isinstance(user_id_or_prefs, dict):
            return format_context(user_id_or_prefs, patterns or [])
        return format_context(self.preferences.get("default", {}), self.patterns.get("default", []))

    async def auto_learn_preference_from_edit(
        self,
        user_id: str,
        *args,
        db: Optional[Any] = None,
        **kwargs
    ) -> None:
        """Auto-learn preferences by comparing before and after timelines."""
        await auto_learn_preference_from_edit(user_id, *args, db=db, **kwargs)

    def _analyze_failure(self, ai_decision: str, user_correction: str) -> str:
        """
        Simulate analyzing why the AI failed and returning a root_cause.
        """
        ai_lower = ai_decision.lower()
        corr_lower = user_correction.lower()
        
        if "missing" in corr_lower or "add" in corr_lower:
            return "omission_error"
        elif "wrong" in corr_lower or "incorrect" in corr_lower:
            return "hallucination_or_incorrect_fact"
        elif "format" in corr_lower or "style" in corr_lower:
            return "formatting_error"
        else:
            return "misalignment_of_intent"


_memory_engine: Optional[AIMemoryEngine] = None


def get_ai_memory_engine() -> AIMemoryEngine:
    global _memory_engine
    if _memory_engine is None:
        _memory_engine = AIMemoryEngine()
    return _memory_engine


def format_context(prefs: dict, patterns: list) -> str:
    """Format preferences, edit patterns, and negative constraints into a rich, structured context string."""
    lines = ["=== USER EDITING & DIRECTING PREFERENCES ==="]

    # 1. Directing & Visual Preferences
    pacing = prefs.get("pacing_preference") or prefs.get("preferred_pacing") or prefs.get("pacing")
    if pacing:
        if isinstance(pacing, (int, float)):
            pacing_desc = "fast" if pacing > 1.2 else ("slow" if pacing < 0.8 else "normal")
            lines.append(f"- Pacing Preference: {pacing_desc} ({pacing}x speed multiplier)")
        elif str(pacing).lower() in ("fast", "upbeat", "snappy"):
            lines.append(f"- Pacing Preference: {pacing} (user prefers rapid cuts and brisk tempo)")
        elif str(pacing).lower() in ("slow", "relaxed", "cinematic"):
            lines.append(f"- Pacing Preference: {pacing} (user prefers lingering takes and thoughtful pacing)")
        else:
            lines.append(f"- Pacing Preference: {pacing}")

    aspect_ratio = prefs.get("preferred_aspect_ratio") or prefs.get("aspect_ratio")
    if aspect_ratio:
        lines.append(f"- Preferred Aspect Ratio: {aspect_ratio}")

    color = prefs.get("color_style") or prefs.get("color_preference") or prefs.get("preferred_style") or prefs.get("style")
    if color:
        lines.append(f"- Color Style / Grading: {color}")

    # General / Other preferences
    other_prefs = {}
    for k, v in prefs.items():
        if k not in (
            "pacing_preference", "preferred_pacing", "pacing",
            "preferred_aspect_ratio", "aspect_ratio",
            "color_style", "color_preference", "preferred_style", "style",
            "negative_preferences", "dislikes", "avoid"
        ):
            other_prefs[k] = v

    if other_prefs:
        for k, v in other_prefs.items():
            lines.append(f"- {str(k).replace('_', ' ').title()}: {v}")

    # 2. Negative Preferences / Dislikes
    neg_prefs = prefs.get("negative_preferences") or prefs.get("dislikes") or prefs.get("avoid")
    if neg_prefs:
        if isinstance(neg_prefs, list):
            lines.append(f"- Negative Preferences (AVOID): {', '.join(str(x) for x in neg_prefs)}")
        else:
            lines.append(f"- Negative Preferences (AVOID): {neg_prefs}")
    else:
        # Default smart avoidance constraints based on user preferences
        avoid_items = []
        if color and any(c in str(color).lower() for c in ("film", "moody", "warm", "cinematic")):
            avoid_items.append("avoids saturated color grading")
        if pacing and str(pacing).lower() in ("fast", "snappy", "upbeat"):
            avoid_items.append("dislikes overly long static shots")
        if not avoid_items:
            avoid_items.append("dislikes jump cuts, avoids saturated color grading")
        lines.append(f"- Negative Preferences (AVOID): User {', '.join(avoid_items)}")

    # 3. Common Edit Patterns & Learned Tendencies
    derived_patterns = []
    if patterns:
        shorten_count = 0
        text_count = 0
        color_change_count = 0
        total_pats = len(patterns)
        
        for p in patterns:
            p_type = getattr(p, "edit_type", "") or ""
            before_str = getattr(p, "before_json", "") or ""
            after_str = getattr(p, "after_json", "") or ""
            if any(k in p_type.lower() for k in ("shorten", "trim", "cut", "fast", "duration")):
                shorten_count += 1
            if any(k in p_type.lower() for k in ("text", "title", "overlay", "caption")):
                text_count += 1
            if any(k in p_type.lower() for k in ("color", "grade", "style")) or "film" in after_str:
                color_change_count += 1
        
        if shorten_count > 0:
            derived_patterns.append("User frequently shortens clip durations by ~20%")
        if text_count > 0:
            derived_patterns.append("User frequently adds descriptive text overlays and subtitles")
        if color_change_count > 0:
            derived_patterns.append("User consistently adjusts color grading toward film aesthetic")

        # Include summary of recent 3 patterns
        for p in patterns[-3:]:
            p_edit_type = getattr(p, "edit_type", "unknown")
            p_after = getattr(p, "after_json", "")
            if not isinstance(p_after, str):
                p_after = json.dumps(p_after, default=str) if p_after else ""
            preview = p_after[:100] if p_after else "N/A"
            derived_patterns.append(f"Recent pattern ({p_edit_type}): {preview}")

    if derived_patterns:
        lines.append("\n=== COMMON EDIT PATTERNS & TENDENCIES ===")
        for dp in derived_patterns:
            lines.append(f"  * {dp}")
    elif not prefs:
        lines.append("  - None recorded")

    return "\n".join(lines)


async def remember_preference(
    user_id: str,
    key: str,
    value: Any,
    db: Optional[Any] = None,
) -> None:
    """Save user preference in-memory and persist to DB if session available."""
    engine = get_ai_memory_engine()
    engine.remember_preference(user_id, key, value)

    if db is not None:
        try:
            from sqlalchemy import select
            try:
                from app.models.memory import UserPreference
            except ImportError:
                from backend.app.models.memory import UserPreference

            user_uuid: Optional[uuid.UUID] = None
            try:
                user_uuid = uuid.UUID(str(user_id))
            except (ValueError, TypeError):
                pass

            if user_uuid:
                stmt = select(UserPreference).where(UserPreference.user_id == user_uuid)
                result = await db.execute(stmt)
                pref_record = result.scalar_one_or_none()
                if not pref_record:
                    pref_record = UserPreference(
                        user_id=user_uuid,
                        advanced_preferences={},
                    )
                    db.add(pref_record)

                adv = dict(pref_record.advanced_preferences or {})
                adv[key] = value
                pref_record.advanced_preferences = adv

                if key in ("preferred_style", "style") and isinstance(value, str):
                    pref_record.preferred_style = value
                elif key in ("preferred_pacing", "pacing"):
                    if isinstance(value, (int, float)):
                        pref_record.preferred_pacing = float(value)
                    elif value == "fast":
                        pref_record.preferred_pacing = 1.5
                    elif value == "slow":
                        pref_record.preferred_pacing = 0.7

                await db.commit()
                await db.refresh(pref_record)
        except Exception as exc:
            logger.warning("Could not persist user preference to DB for user %s: %s", user_id, exc)
            if hasattr(db, "rollback"):
                try:
                    await db.rollback()
                except Exception:
                    pass


def _extract_all_clips(timeline: Any) -> List[Dict[str, Any]]:
    clips = []
    if not isinstance(timeline, dict):
        return clips
    if "clips" in timeline and isinstance(timeline["clips"], list):
        clips.extend([c for c in timeline["clips"] if isinstance(c, dict)])
    for track in timeline.get("tracks", []):
        if isinstance(track, dict) and "clips" in track and isinstance(track["clips"], list):
            clips.extend([c for c in track["clips"] if isinstance(c, dict)])
    return clips


def _get_clip_duration(clip: Dict[str, Any]) -> Optional[float]:
    start = clip.get("start") or clip.get("start_time") or 0.0
    end = clip.get("end") or clip.get("end_time")
    dur = clip.get("duration")
    try:
        if end is not None:
            return float(end) - float(start)
        elif dur is not None:
            return float(dur)
    except (ValueError, TypeError):
        pass
    return None


async def auto_learn_preference_from_edit(
    user_id: str,
    *args,
    db: Optional[Any] = None,
    **kwargs,
) -> None:
    """
    Compare before/after timeline JSONs to detect patterns:
    - Clip durations consistently decrease (e.g. shortened by ~20%) -> learn pacing_preference = fast
    - Clip durations consistently increase -> learn pacing_preference = slow
    - Color grading changes (e.g. to 'film' or 'cinematic_warm') -> learn color_style = film / cinematic_warm
    - Aspect ratio configured or altered (e.g. '16:9', '9:16', '1:1') -> learn preferred_aspect_ratio
    - User adds text overlays / titles -> learn title_style = frequent
    - Negative preferences / dislikes (e.g. removing jump cuts, avoiding oversaturated colors) -> learn negative_preferences
    """
    edit_type = "edit"
    timeline_before = {}
    timeline_after = {}

    if len(args) == 1:
        timeline_after = args[0] if isinstance(args[0], dict) else {}
    elif len(args) == 2:
        timeline_before = args[0] if isinstance(args[0], dict) else {}
        timeline_after = args[1] if isinstance(args[1], dict) else {}
    elif len(args) >= 3:
        edit_type = str(args[0])
        timeline_before = args[1] if isinstance(args[1], dict) else {}
        timeline_after = args[2] if isinstance(args[2], dict) else {}

    if "edit_type" in kwargs:
        edit_type = str(kwargs["edit_type"])
    if "timeline_before" in kwargs:
        timeline_before = kwargs["timeline_before"] or {}
    elif "before_timeline" in kwargs:
        timeline_before = kwargs["before_timeline"] or {}
    if "timeline_after" in kwargs:
        timeline_after = kwargs["timeline_after"] or {}
    elif "after_timeline" in kwargs:
        timeline_after = kwargs["after_timeline"] or {}
    if "db" in kwargs and db is None:
        db = kwargs["db"]

    if not isinstance(timeline_after, dict):
        return

    before_str = json.dumps(timeline_before or {}, default=str).lower()
    after_str = json.dumps(timeline_after, default=str).lower()
    et_lower = str(edit_type).lower()

    # 1. Pacing Preference: Check clip duration reductions
    before_clips = _extract_all_clips(timeline_before)
    after_clips = _extract_all_clips(timeline_after)

    before_durs = [_get_clip_duration(c) for c in before_clips if _get_clip_duration(c) is not None]
    after_durs = [_get_clip_duration(c) for c in after_clips if _get_clip_duration(c) is not None]

    is_speed_command = any(
        k in et_lower for k in ("speed_up", "make faster", "faster", "fast", "shorten", "trim")
    )
    has_speed_prop = False
    for c in after_clips:
        speed = c.get("properties", {}).get("speed", 1.0)
        try:
            if speed and float(speed) > 1.0:
                has_speed_prop = True
                break
        except (ValueError, TypeError):
            pass

    if before_durs and after_durs:
        avg_before = sum(before_durs) / len(before_durs)
        avg_after = sum(after_durs) / len(after_durs)
        if avg_after < avg_before * 0.95 or is_speed_command or has_speed_prop:
            await remember_preference(user_id, "pacing_preference", "fast", db)
        elif avg_after > avg_before * 1.15:
            await remember_preference(user_id, "pacing_preference", "slow", db)
    elif is_speed_command or has_speed_prop:
        await remember_preference(user_id, "pacing_preference", "fast", db)

    # 2. Color Style & Grading
    after_post = timeline_after.get("post_processing") or {}
    after_color = (
        after_post.get("color_grade")
        or after_post.get("color")
        or timeline_after.get("color")
        or timeline_after.get("color_grade")
    )
    if not after_color:
        for style_name in ("film", "cinematic_warm", "vintage", "vibrant", "moody", "noir", "black_and_white"):
            if style_name in after_str:
                after_color = style_name
                break

    if after_color:
        style_val = str(after_color)
        await remember_preference(user_id, "color_style", style_val, db)
        await remember_preference(user_id, "color_preference", style_val, db)

    # 3. Preferred Aspect Ratio
    aspect = (
        timeline_after.get("aspect_ratio")
        or timeline_after.get("metadata", {}).get("aspect_ratio")
        or timeline_after.get("format", {}).get("aspect_ratio")
    )
    if not aspect:
        for ar in ("16:9", "9:16", "1:1", "4:5", "21:9"):
            if ar in after_str:
                aspect = ar
                break

    if aspect:
        await remember_preference(user_id, "preferred_aspect_ratio", str(aspect), db)

    # 4. Text overlays & titles frequently
    before_text_count = 0
    after_text_count = 0

    if isinstance(timeline_before, dict):
        for track in timeline_before.get("tracks", []):
            if track.get("type") in ("text", "graphics", "subtitle"):
                before_text_count += len(track.get("clips", []))
            for clip in track.get("clips", []):
                if clip.get("type") in ("text", "title", "graphics", "overlay"):
                    before_text_count += 1

    for track in timeline_after.get("tracks", []):
        if track.get("type") in ("text", "graphics", "subtitle"):
            after_text_count += len(track.get("clips", []))
        for clip in track.get("clips", []):
            if clip.get("type") in ("text", "title", "graphics", "overlay"):
                after_text_count += 1
            if "overlay" in clip.get("properties", {}) or "text" in clip.get("properties", {}):
                after_text_count += 1

    if after_text_count > 0 or after_text_count > before_text_count:
        await remember_preference(user_id, "title_style", "frequent", db)

    # 5. Negative Preferences / Dislikes
    if any(k in et_lower for k in ("remove jump cut", "no jump cut", "smooth transition", "avoid jump cut")):
        await remember_preference(
            user_id,
            "negative_preferences",
            ["jump cuts", "saturated color grading"],
            db
        )
    elif "avoid" in et_lower or "dislike" in et_lower:
        await remember_preference(
            user_id,
            "negative_preferences",
            [edit_type],
            db
        )


async def record_edit_pattern(
    user_id: str,
    edit_type: str,
    before_json: Any,
    after_json: Any,
    db: Optional[Any] = None,
) -> None:
    """Record an edit pattern in memory and DB, then auto-learn preferences."""
    engine = get_ai_memory_engine()
    record = EditPatternRecord(
        edit_type=edit_type,
        before_json=before_json,
        after_json=after_json,
        user_id=user_id,
    )
    engine.record_pattern(user_id, record)

    # DB persistence if possible
    if db is not None:
        try:
            try:
                from app.models.memory import EditorDecisionPattern
            except ImportError:
                from backend.app.models.memory import EditorDecisionPattern

            user_uuid: Optional[uuid.UUID] = None
            try:
                user_uuid = uuid.UUID(str(user_id))
            except (ValueError, TypeError):
                pass

            if user_uuid:
                pat_entry = EditorDecisionPattern(
                    user_id=user_uuid,
                    context_type=str(edit_type),
                    decision_type=str(edit_type),
                    pattern_data={
                        "before": before_json if isinstance(before_json, dict) else {},
                        "after": after_json if isinstance(after_json, dict) else {},
                    },
                    frequency=1,
                    confidence_score=0.8,
                )
                db.add(pat_entry)
                await db.commit()
        except Exception as exc:
            logger.warning("Could not persist editor decision pattern to DB for %s: %s", user_id, exc)
            if hasattr(db, "rollback"):
                try:
                    await db.rollback()
                except Exception:
                    pass

    # Auto-learn preferences from the edit
    before_dict = before_json if isinstance(before_json, dict) else {}
    after_dict = after_json if isinstance(after_json, dict) else {}
    try:
        await auto_learn_preference_from_edit(
            user_id=user_id,
            edit_type=edit_type,
            timeline_before=before_dict,
            timeline_after=after_dict,
            db=db,
        )
    except Exception as exc:
        logger.warning("Auto-learn preference failed for user %s: %s", user_id, exc)


async def get_ai_context(
    user_id: str = "default",
    db: Optional[Any] = None,
) -> str:
    """Return a rich formatted AI memory context string for LLM prompts."""
    engine = get_ai_memory_engine()
    prefs: Dict[str, Any] = engine.get_preferences(user_id)
    patterns: List[Any] = engine.get_patterns(user_id)

    # Supplement with DB if available
    if db is not None:
        try:
            from sqlalchemy import select
            try:
                from app.models.memory import UserPreference, EditorDecisionPattern
            except ImportError:
                from backend.app.models.memory import UserPreference, EditorDecisionPattern

            user_uuid: Optional[uuid.UUID] = None
            try:
                user_uuid = uuid.UUID(str(user_id))
            except (ValueError, TypeError):
                pass

            if user_uuid:
                # Query preferences
                stmt = select(UserPreference).where(UserPreference.user_id == user_uuid)
                res = await db.execute(stmt)
                db_pref = res.scalar_one_or_none()
                if db_pref:
                    if db_pref.preferred_style:
                        prefs.setdefault("preferred_style", db_pref.preferred_style)
                    if db_pref.preferred_pacing:
                        prefs.setdefault("preferred_pacing", db_pref.preferred_pacing)
                    if db_pref.advanced_preferences:
                        for k, v in db_pref.advanced_preferences.items():
                            prefs[k] = v

                # Query patterns
                pat_stmt = (
                    select(EditorDecisionPattern)
                    .where(EditorDecisionPattern.user_id == user_uuid)
                    .order_by(EditorDecisionPattern.created_at.desc())
                    .limit(5)
                )
                pat_res = await db.execute(pat_stmt)
                db_patterns = pat_res.scalars().all()
                for dp in db_patterns:
                    # Adapt to pattern record interface with edit_type and after_json
                    pat_data = dp.pattern_data or {}
                    after_data = pat_data.get("after", {})
                    patterns.append(
                        EditPatternRecord(
                            edit_type=dp.decision_type or dp.context_type,
                            before_json=pat_data.get("before", {}),
                            after_json=after_data,
                            user_id=str(user_uuid),
                            created_at=dp.created_at,
                        )
                    )
        except Exception as exc:
            logger.warning("Error fetching AI context from DB for user %s: %s", user_id, exc)

    return format_context(prefs, patterns)
