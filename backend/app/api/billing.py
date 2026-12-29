"""Billing API — usage tracking, plan catalog, and plan selection."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models import User
from app.services.billing_service import PLAN_CATALOG, _PLANS_BY_NAME, get_billing_service

router = APIRouter()


class SubscribeRequest(BaseModel):
    plan: str


@router.get("/usage")
async def get_usage(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return user-scoped render and storage usage stats."""
    return await get_billing_service().get_usage(current_user, db)


@router.get("/plan")
async def get_plan(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the authenticated user's active plan details."""
    plan_name = await get_billing_service().get_user_plan(current_user, db)
    info = _PLANS_BY_NAME.get(plan_name, PLAN_CATALOG[0])
    return {"plan": plan_name, "features": info["features"]}


@router.get("/plans")
async def list_plans(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return all available plans and indicate which plan is active."""
    active = await get_billing_service().get_user_plan(current_user, db)
    plans = [{**p, "current": p["name"] == active} for p in PLAN_CATALOG]
    return {"plans": plans, "current_plan": active}


@router.post("/subscribe")
async def subscribe_plan(
    body: SubscribeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Switch plan. Free (self-hosted) is self-service; paid tiers are
    NOT free upgrades -- without a payment provider they return an
    honest 501, except a superuser comping their own account."""
    try:
        return await get_billing_service().set_user_plan(
            current_user, body.plan, db,
            allow_paid=bool(current_user.is_superuser),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
