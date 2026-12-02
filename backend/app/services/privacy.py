"""Privacy & Data Governance Manager (Phase 40): Opt-in consent, retention, GDPR export."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Dict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.error_event import ErrorEvent
from app.models.memory import EditorDecisionPattern, UserPreference
from app.models.project import Project
from app.models.user import User


class PrivacyViolationError(Exception):
    """Exception raised when media is not opted-in for AI training."""


DEFAULT_PRIVACY_SETTINGS: Dict[str, Any] = {
    "ai_training_opt_in": False,
    "analytics_opt_in": True,
    "retention_days": 365,
    "updated_at": None,
}


class PrivacyManager:
    """Manages user privacy settings, training opt-in checks, and GDPR data exports."""

    def __init__(self, db_session: AsyncSession | None = None) -> None:
        self.db_session = db_session

    async def get_settings(self, db: AsyncSession, user: User) -> Dict[str, Any]:
        pref = (
            await db.execute(
                select(UserPreference).where(UserPreference.user_id == user.id)
            )
        ).scalar_one_or_none()
        stored = ((pref.advanced_preferences or {}).get("privacy")) if pref else None
        merged = dict(DEFAULT_PRIVACY_SETTINGS)
        if isinstance(stored, dict):
            merged.update(stored)
        return merged

    async def update_settings(
        self,
        db: AsyncSession,
        user: User,
        *,
        ai_training_opt_in: bool | None = None,
        analytics_opt_in: bool | None = None,
        retention_days: int | None = None,
    ) -> Dict[str, Any]:
        pref = (
            await db.execute(
                select(UserPreference).where(UserPreference.user_id == user.id)
            )
        ).scalar_one_or_none()
        if not pref:
            pref = UserPreference(user_id=user.id, advanced_preferences={})
            db.add(pref)
            await db.flush()

        current = await self.get_settings(db, user)
        if ai_training_opt_in is not None:
            current["ai_training_opt_in"] = bool(ai_training_opt_in)
        if analytics_opt_in is not None:
            current["analytics_opt_in"] = bool(analytics_opt_in)
        if retention_days is not None:
            current["retention_days"] = max(7, min(3650, int(retention_days)))
        current["updated_at"] = datetime.now(UTC).isoformat()

        adv = dict(pref.advanced_preferences or {})
        adv["privacy"] = current
        pref.advanced_preferences = adv
        await db.commit()
        return current

    async def assert_training_allowed(self, db: AsyncSession, user: User) -> None:
        cfg = await self.get_settings(db, user)
        if not cfg.get("ai_training_opt_in", False):
            raise PrivacyViolationError(
                "User has not opted in to AI dataset extraction / model training."
            )

    async def export_user_data(self, db: AsyncSession, user: User) -> Dict[str, Any]:
        projects = (
            await db.execute(select(Project).where(Project.user_id == user.id))
        ).scalars().all()
        patterns = (
            await db.execute(
                select(EditorDecisionPattern).where(EditorDecisionPattern.user_id == user.id)
            )
        ).scalars().all()
        project_ids = [p.id for p in projects]
        errors = []
        if project_ids:
            errors = (
                await db.execute(
                    select(ErrorEvent).where(ErrorEvent.project_id.in_(project_ids))
                )
            ).scalars().all()

        privacy_cfg = await self.get_settings(db, user)
        return {
            "exported_at": datetime.now(UTC).isoformat(),
            "user": {
                "id": str(user.id),
                "email": user.email,
                "full_name": user.full_name,
                "created_at": user.created_at.isoformat() if user.created_at else None,
            },
            "privacy_settings": privacy_cfg,
            "projects": [
                {
                    "id": str(p.id),
                    "name": p.name,
                    "platform": p.platform,
                    "created_at": p.created_at.isoformat() if p.created_at else None,
                }
                for p in projects
            ],
            "decision_patterns_count": len(patterns),
            "error_events_count": len(errors),
        }
