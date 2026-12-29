"""User-scoped billing, plan catalog, and usage tracking service."""

from __future__ import annotations

from typing import Any, Dict, List

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.media import MediaAsset
from app.models.memory import UserPreference
from app.models.project import Project
from app.models.rendering import RenderJob, RenderJobStatus
from app.models.user import User

PLAN_CATALOG: List[Dict[str, Any]] = [
    {
        "name": "self-hosted",
        "price_usd": 0,
        "price_label": "Free (Self-Hosted)",
        "render_minutes_limit": None,
        "storage_gb_limit": None,
        "ai_calls_limit": None,
        "features": [
            "Unlimited local projects",
            "Unlimited FFmpeg renders",
            "Local LLM AI Director & Critic",
            "Whisper subtitles & smart cuts",
            "Color grading, multicam & plugins",
        ],
    },
    {
        "name": "pro",
        "price_usd": 29,
        "price_label": "$29/mo",
        "render_minutes_limit": 600,
        "storage_gb_limit": 250,
        "ai_calls_limit": 5000,
        "features": [
            "Everything in Self-Hosted",
            "250 GB managed S3 media storage",
            "600 cloud render minutes / month",
            "Priority GPU worker queue",
        ],
    },
    {
        "name": "enterprise",
        "price_usd": 99,
        "price_label": "$99/mo",
        "render_minutes_limit": None,
        "storage_gb_limit": 2000,
        "ai_calls_limit": None,
        "features": [
            "Everything in Pro",
            "2 TB S3 storage + custom retention",
            "Unlimited AI & render minutes",
            "Dedicated workers & audit logs",
        ],
    },
]

_PLANS_BY_NAME = {p["name"]: p for p in PLAN_CATALOG}


class BillingService:
    """Computes user-scoped render/storage usage and persists active tier."""

    async def get_user_plan(self, user: User, db: AsyncSession) -> str:
        pref = (
            await db.execute(select(UserPreference).where(UserPreference.user_id == user.id))
        ).scalar_one_or_none()
        if pref and isinstance(pref.advanced_preferences, dict):
            plan = pref.advanced_preferences.get("subscription_plan")
            if plan in _PLANS_BY_NAME:
                return str(plan)
        return "self-hosted"

    async def set_user_plan(
        self, user: User, plan_name: str, db: AsyncSession,
        *, allow_paid: bool = False,
    ) -> Dict[str, Any]:
        normalized = plan_name.strip().lower()
        if normalized not in _PLANS_BY_NAME:
            raise ValueError(f"Unknown plan '{plan_name}'. Choose from: {list(_PLANS_BY_NAME.keys())}")
        # No payment provider is integrated: a paid plan must never be
        # self-granted for free (H-2). Only an admin-comped assignment
        # (allow_paid, superuser-gated at the API) may set a paid tier.
        if _PLANS_BY_NAME[normalized]["price_usd"] > 0 and not allow_paid:
            raise PermissionError(
                "Paid plans require a completed payment; no payment "
                "provider is configured on this deployment."
            )

        pref = (
            await db.execute(select(UserPreference).where(UserPreference.user_id == user.id))
        ).scalar_one_or_none()
        if pref is None:
            pref = UserPreference(user_id=user.id, advanced_preferences={"subscription_plan": normalized})
            db.add(pref)
        else:
            adv = dict(pref.advanced_preferences or {})
            adv["subscription_plan"] = normalized
            pref.advanced_preferences = adv
        await db.commit()
        return {"status": "subscribed", "plan": normalized, "details": _PLANS_BY_NAME[normalized]}

    async def get_usage(self, user: User, db: AsyncSession) -> Dict[str, Any]:
        plan_name = await self.get_user_plan(user, db)
        plan_info = _PLANS_BY_NAME.get(plan_name, PLAN_CATALOG[0])

        render_res = await db.execute(
            select(func.count(RenderJob.id), func.coalesce(func.sum(RenderJob.duration), 0))
            .join(Project, Project.id == RenderJob.project_id)
            .where(Project.user_id == user.id, RenderJob.status == RenderJobStatus.COMPLETED)
        )
        render_count, render_seconds = render_res.one()

        storage_res = await db.execute(
            select(func.coalesce(func.sum(MediaAsset.file_size), 0))
            .join(Project, Project.id == MediaAsset.project_id)
            .where(Project.user_id == user.id)
        )
        total_bytes = storage_res.scalar() or 0

        storage_gb = round(total_bytes / (1024 ** 3), 3)
        render_minutes = round((render_seconds or 0) / 60, 2)

        return {
            "plan": plan_name,
            "usage": {
                "renders_completed": render_count,
                "render_minutes_used": render_minutes,
                "storage_used_gb": storage_gb,
            },
            "limits": {
                "render_minutes": plan_info["render_minutes_limit"],
                "storage_gb": plan_info["storage_gb_limit"],
            },
            # Honest: catalog limits are displayed, not enforced at
            # upload/render entry points (self-hosted is unlimited).
            "limits_enforced": False,
            # Flat convenience keys for dashboard widgets
            "storage_gb": storage_gb,
            "renders_this_month": render_count,
            "render_minutes_used": render_minutes,
        }


_billing_service = BillingService()


def get_billing_service() -> BillingService:
    return _billing_service
