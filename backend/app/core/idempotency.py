"""Idempotency-Key support for key POSTs (upload / export / auto-editor).

Semantics (per user + endpoint + key):
- First request claims the key (``in_progress`` row; the unique
  constraint makes concurrent duplicates lose), runs, and stores its
  JSON response (``completed``).
- Retry with the same key and same request fingerprint replays the
  stored response without re-executing.
- Same key but a different fingerprint -> 422 (key reuse bug).
- Duplicate while the first is still running -> 409 + Retry-After.
- If the first attempt fails, its claim is deleted so a retry may run.

Requests without an ``Idempotency-Key`` header are untouched (header is
opt-in; existing clients keep working).  Keys are capped at 255 chars.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.reliability import IdempotencyKey

MAX_KEY_LENGTH = 255


def request_fingerprint(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str).encode()
    return hashlib.sha256(canonical).hexdigest()


def normalize_key(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    key = raw.strip()
    if not key:
        return None
    if len(key) > MAX_KEY_LENGTH:
        raise HTTPException(status_code=422, detail="Idempotency-Key too long")
    return key


async def claim_or_replay(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    endpoint: str,
    key: Optional[str],
    fingerprint: str,
) -> Optional[dict[str, Any]]:
    """Claim ``key`` for execution, or return the stored replay response.

    Returns ``None`` when the caller should execute (no key, or claim
    won).  Raises 409/422 for in-flight duplicates / fingerprint reuse.
    """
    if key is None:
        return None
    row = IdempotencyKey(
        user_id=user_id,
        endpoint=endpoint,
        key=key,
        request_hash=fingerprint,
        status="in_progress",
    )
    db.add(row)
    try:
        await db.commit()
        return None
    except IntegrityError:
        await db.rollback()
    existing = (
        await db.execute(
            select(IdempotencyKey).where(
                IdempotencyKey.user_id == user_id,
                IdempotencyKey.endpoint == endpoint,
                IdempotencyKey.key == key,
            )
        )
    ).scalar_one_or_none()
    if existing is None:  # claim deleted concurrently; treat as in-flight
        raise HTTPException(
            status_code=409,
            detail="Request with this Idempotency-Key is in progress",
            headers={"Retry-After": "2"},
        )
    if existing.request_hash != fingerprint:
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key already used with a different request",
        )
    if existing.status == "completed" and existing.response_json is not None:
        return dict(existing.response_json)
    raise HTTPException(
        status_code=409,
        detail="Request with this Idempotency-Key is in progress",
        headers={"Retry-After": "2"},
    )


async def complete_claim(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    endpoint: str,
    key: Optional[str],
    response_status: int,
    response: dict[str, Any],
) -> None:
    if key is None:
        return
    await db.execute(
        update(IdempotencyKey)
        .where(
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.endpoint == endpoint,
            IdempotencyKey.key == key,
        )
        .values(
            status="completed",
            response_status=response_status,
            response_json=response,
        )
    )
    await db.commit()


async def release_claim(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    endpoint: str,
    key: Optional[str],
) -> None:
    """Drop an in-progress claim after failure so a retry may execute."""
    if key is None:
        return
    try:
        await db.execute(
            delete(IdempotencyKey).where(
                IdempotencyKey.user_id == user_id,
                IdempotencyKey.endpoint == endpoint,
                IdempotencyKey.key == key,
                IdempotencyKey.status == "in_progress",
            )
        )
        await db.commit()
    except Exception:
        await db.rollback()
