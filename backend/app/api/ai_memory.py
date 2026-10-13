"""AI Memory API — Phase 24.

Stores and retrieves per-user preferences + edit patterns so the AI
Swarm picks up the user's style automatically on every run.
"""

import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User
from app.models.memory import UserPreference, EditorDecisionPattern

router = APIRouter()


# ── Schemas ────────────────────────────────────────────────────────────────────

class PreferenceIn(BaseModel):
    key: str
    value: Any


class PatternIn(BaseModel):
    edit_type: str
    before_json: Any
    after_json: Any
    project_id: Optional[str] = None


# ── Preferences ────────────────────────────────────────────────────────────────

@router.post("/preferences")
async def save_preference(
    body: PreferenceIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Upsert a single preference key for the authenticated user."""
    result = await db.execute(
        select(UserPreference).where(
            UserPreference.user_id == current_user.id,
            UserPreference.preference_key == body.key,
        )
    )
    pref = result.scalar_one_or_none()

    import json as _json
    serialized = _json.dumps(body.value) if not isinstance(body.value, str) else body.value

    if pref:
        pref.preference_value = serialized
    else:
        pref = UserPreference(
            user_id=current_user.id,
            preference_key=body.key,
            preference_value=serialized,
        )
        db.add(pref)

    await db.commit()
    await db.refresh(pref)
    return {"key": pref.preference_key, "value": body.value}


@router.get("/preferences")
async def get_preferences(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Return all preferences as a flat dict."""
    import json as _json
    result = await db.execute(
        select(UserPreference).where(UserPreference.user_id == current_user.id)
    )
    prefs = result.scalars().all()
    out: Dict[str, Any] = {}
    for p in prefs:
        try:
            out[p.preference_key] = _json.loads(p.preference_value)
        except Exception:
            out[p.preference_key] = p.preference_value
    return out


# ── Edit Patterns ──────────────────────────────────────────────────────────────

@router.post("/patterns")
async def record_pattern(
    body: PatternIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Record what the user corrected so the AI can learn next time."""
    import json as _json

    pattern = EditorDecisionPattern(
        user_id=current_user.id,
        edit_type=body.edit_type,
        context_json=_json.dumps(
            {"project_id": body.project_id, "before": body.before_json}
        ),
        decision_json=_json.dumps(body.after_json),
    )
    db.add(pattern)
    await db.commit()
    await db.refresh(pattern)
    return {"pattern_id": str(pattern.id), "edit_type": pattern.edit_type}


@router.get("/patterns")
async def list_patterns(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> List[Dict]:
    result = await db.execute(
        select(EditorDecisionPattern)
        .where(EditorDecisionPattern.user_id == current_user.id)
        .order_by(EditorDecisionPattern.created_at.desc())
        .limit(50)
    )
    patterns = result.scalars().all()
    import json as _json
    return [
        {
            "pattern_id": str(p.id),
            "edit_type": p.edit_type,
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in patterns
    ]


# ── AI Context String ──────────────────────────────────────────────────────────

@router.get("/context")
async def get_ai_context(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, str]:
    """Return a formatted string injected into LLM system prompts."""
    import json as _json

    # Fetch preferences
    result = await db.execute(
        select(UserPreference).where(UserPreference.user_id == current_user.id)
    )
    prefs = result.scalars().all()
    pref_dict: Dict[str, Any] = {}
    for p in prefs:
        try:
            pref_dict[p.preference_key] = _json.loads(p.preference_value)
        except Exception:
            pref_dict[p.preference_key] = p.preference_value

    # Fetch recent patterns (top 5 edit types)
    pat_result = await db.execute(
        select(EditorDecisionPattern)
        .where(EditorDecisionPattern.user_id == current_user.id)
        .order_by(EditorDecisionPattern.created_at.desc())
        .limit(20)
    )
    patterns = pat_result.scalars().all()
    from collections import Counter
    edit_counts = Counter(p.edit_type for p in patterns)

    context_parts: List[str] = []
    if pref_dict:
        pref_str = ", ".join(f"{k}={v}" for k, v in pref_dict.items())
        context_parts.append(f"User preferences: {pref_str}")
    if edit_counts:
        top = ", ".join(f"{et}({c}x)" for et, c in edit_counts.most_common(5))
        context_parts.append(f"Frequent corrections: {top}")

    context = ". ".join(context_parts) if context_parts else "No user preferences recorded yet."
    return {"context": context}
