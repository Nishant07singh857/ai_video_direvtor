"""Infra/security limits wave (fix/kami-infra-security, 2026-12-23).

PyJWT migration, Redis-backed rate limit + admission lock (fake Redis
implementing the Lua semantics), idempotency keys, transactional
outbox relay, async batch-export job claim.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select

pytestmark = pytest.mark.asyncio

ROOT = Path(__file__).resolve().parents[2]


# --- PyJWT -----------------------------------------------------------------

async def test_pyjwt_roundtrip_and_tamper_rejected():
    from app.core.security import create_access_token, verify_token

    token = create_access_token("user-123")
    payload = verify_token(token)
    assert payload and payload["sub"] == "user-123" and payload["jti"]
    head, body, sig = token.split(".")
    forged = f"{head}.{body}.{'A' * len(sig)}"
    assert verify_token(forged) is None
    expired = create_access_token("user-123", expires_delta=timedelta(seconds=-5))
    assert verify_token(expired) is None


async def test_legacy_hs256_token_still_verifies():
    """Tokens issued by python-jose pre-migration are plain JWS HS256."""
    from app.core.config import settings
    from app.core.security import verify_token

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = b64(json.dumps(
        {"sub": "legacy-user", "exp": int(time.time()) + 600, "jti": "abc"}
    ).encode())
    sig = b64(hmac.new(
        settings.SECRET_KEY.encode(), f"{header}.{body}".encode(), hashlib.sha256
    ).digest())
    payload = verify_token(f"{header}.{body}.{sig}")
    assert payload and payload["sub"] == "legacy-user"
    # alg=none must never verify
    none_header = b64(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    assert verify_token(f"{none_header}.{body}.") is None


async def test_python_jose_gone_from_deps():
    req = (ROOT / "backend/requirements.txt").read_text()
    assert "python-jose" not in req
    assert "PyJWT==" in req
    assert "fastapi==0.110" not in req


# --- Fake Redis (Lua semantics) ---------------------------------------------

class FakeRedis:
    def __init__(self):
        self.zsets: dict[str, list[tuple[float, str]]] = {}
        self.kv: dict[str, str] = {}

    async def eval(self, script, numkeys, key, *args):
        if "ZREMRANGEBYSCORE" in script:
            now, window, limit, member = float(args[0]), float(args[1]), int(args[2]), args[3]
            bucket = [(s, m) for s, m in self.zsets.get(key, []) if s > now - window]
            if len(bucket) >= limit:
                self.zsets[key] = bucket
                return [0, max(1.0, window - (now - min(s for s, _ in bucket)))]
            bucket.append((now, member))
            self.zsets[key] = bucket
            return [1, 0]
        # lock release: compare token then delete
        if self.kv.get(key) == args[0]:
            del self.kv[key]
            return 1
        return 0

    async def set(self, key, value, nx=False, px=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True


async def test_redis_rate_limit_shared_across_instances():
    from app.core.rate_limit import SlidingWindowRateLimiter

    fake = FakeRedis()

    async def factory():
        return fake

    worker_a = SlidingWindowRateLimiter(redis_factory=factory)
    worker_b = SlidingWindowRateLimiter(redis_factory=factory)
    assert await worker_a.check("auth:login|1.2.3.4", 3, 60) is None
    assert await worker_b.check("auth:login|1.2.3.4", 3, 60) is None
    assert await worker_a.check("auth:login|1.2.3.4", 3, 60) is None
    retry = await worker_b.check("auth:login|1.2.3.4", 3, 60)
    assert retry is not None and retry >= 1
    # different bucket unaffected
    assert await worker_b.check("auth:login|5.6.7.8", 3, 60) is None


async def test_rate_limit_fallback_when_redis_down():
    from app.core.rate_limit import SlidingWindowRateLimiter

    calls = [0]

    async def factory():
        calls[0] += 1
        raise ConnectionError("redis down")

    limiter = SlidingWindowRateLimiter(redis_factory=factory)
    assert await limiter.check("k", 2, 60) is None
    assert await limiter.check("k", 2, 60) is None
    assert await limiter.check("k", 2, 60) is not None  # still limited, not open
    assert calls[0] == 1  # backoff: no per-request redis retry


async def test_queue_lock_mutual_exclusion_via_redis():
    from app.core.queue_lock import render_queue_lock

    fake = FakeRedis()

    async def factory():
        return fake

    order: list[str] = []

    async def holder(name: str, delay: float):
        async with render_queue_lock(redis_factory=factory):
            order.append(f"{name}-in")
            await asyncio.sleep(delay)
            order.append(f"{name}-out")

    await asyncio.gather(holder("a", 0.15), holder("b", 0.01))
    assert order in (["a-in", "a-out", "b-in", "b-out"],
                     ["b-in", "b-out", "a-in", "a-out"])


async def test_queue_lock_fallback_local_when_redis_down():
    from app.core.queue_lock import render_queue_lock

    async def factory():
        raise ConnectionError("redis down")

    order: list[str] = []

    async def holder(name: str, delay: float):
        async with render_queue_lock(redis_factory=factory):
            order.append(f"{name}-in")
            await asyncio.sleep(delay)
            order.append(f"{name}-out")

    await asyncio.gather(holder("a", 0.1), holder("b", 0.01))
    assert order[1].endswith("-out")  # serialized, no interleave


# --- Idempotency -------------------------------------------------------------

async def test_idempotency_claim_replay_conflict(db_session, test_user):
    from app.core.idempotency import (
        claim_or_replay,
        complete_claim,
        release_claim,
        request_fingerprint,
    )

    uid = test_user.id
    fp = request_fingerprint({"a": 1})
    assert await claim_or_replay(
        db_session, user_id=uid, endpoint="render.export",
        key="k1", fingerprint=fp,
    ) is None
    # duplicate while in progress -> 409
    with pytest.raises(HTTPException) as exc:
        await claim_or_replay(
            db_session, user_id=uid, endpoint="render.export",
            key="k1", fingerprint=fp,
        )
    assert exc.value.status_code == 409
    await complete_claim(
        db_session, user_id=uid, endpoint="render.export", key="k1",
        response_status=202, response={"render_job_id": "xyz"},
    )
    replay = await claim_or_replay(
        db_session, user_id=uid, endpoint="render.export",
        key="k1", fingerprint=fp,
    )
    assert replay == {"render_job_id": "xyz"}
    # same key, different request -> 422
    with pytest.raises(HTTPException) as exc:
        await claim_or_replay(
            db_session, user_id=uid, endpoint="render.export",
            key="k1", fingerprint=request_fingerprint({"a": 2}),
        )
    assert exc.value.status_code == 422
    # released claim may execute again
    assert await claim_or_replay(
        db_session, user_id=uid, endpoint="render.export",
        key="k2", fingerprint=fp,
    ) is None
    await release_claim(
        db_session, user_id=uid, endpoint="render.export", key="k2"
    )
    assert await claim_or_replay(
        db_session, user_id=uid, endpoint="render.export",
        key="k2", fingerprint=fp,
    ) is None


# --- Outbox ------------------------------------------------------------------

async def test_outbox_staged_with_job_and_relay_closes_finished(
    db_session, test_project
):
    from app.core.outbox import relay_pending_outbox, stage_render_dispatch
    from app.models import RenderJob, RenderJobStatus, RenderJobType
    from app.models.reliability import OutboxEvent

    job = RenderJob(
        project_id=test_project.id, timeline_id=None,
        job_type=RenderJobType.EXPORT, preset_id=None,
        status=RenderJobStatus.COMPLETED, progress=100,
    )
    db_session.add(job)
    stage_render_dispatch(db_session, job)
    await db_session.commit()

    event = (await db_session.execute(select(OutboxEvent))).scalar_one()
    assert event.status == "pending"
    assert event.payload["render_job_id"] == str(job.id)

    result = await relay_pending_outbox(older_than_seconds=0)
    assert result["closed"] == 1
    await db_session.refresh(event)
    assert event.status == "dispatched"


async def test_outbox_relay_redispatches_queued_job(
    db_session, test_project, monkeypatch
):
    from app.core.outbox import relay_pending_outbox, stage_render_dispatch
    from app.models import RenderJob, RenderJobStatus, RenderJobType, Timeline
    from app.workers import dispatch as dispatch_module

    timeline = Timeline(project_id=test_project.id, version_number=1, timeline_json={}, total_duration=0.0)
    db_session.add(timeline)
    await db_session.commit()
    job = RenderJob(
        project_id=test_project.id, timeline_id=timeline.id,
        job_type=RenderJobType.EXPORT, preset_id=None,
        status=RenderJobStatus.QUEUED, progress=0,
    )
    db_session.add(job)
    stage_render_dispatch(db_session, job)
    await db_session.commit()

    dispatched = []

    async def fake_dispatch(timeline_id, job_id, preset_id, fallback_factory=None):
        dispatched.append((timeline_id, job_id))
        from app.core.outbox import mark_outbox_dispatched

        await mark_outbox_dispatched(job_id)
        return "queued"

    monkeypatch.setattr(dispatch_module, "dispatch_export_render", fake_dispatch)
    result = await relay_pending_outbox(older_than_seconds=0)
    assert result["relayed"] == 1
    assert dispatched == [(timeline.id, job.id)]


# --- Batch export async job ---------------------------------------------------

async def test_batch_export_job_claim_is_idempotent(db_session, test_user, monkeypatch):
    from app.models.reliability import BatchExportJob
    from app.services import batch_export_service

    job = BatchExportJob(
        user_id=test_user.id, status="queued", input_path="/tmp/in.mp4",
        output_dir="/tmp/out", presets=["youtube_1080p"], base_name="export",
    )
    db_session.add(job)
    await db_session.commit()
    await db_session.refresh(job)

    class FakeSvc:
        async def batch_export(self, *args):
            return [{"preset": "youtube_1080p", "output_path": "/tmp/out/x.mp4",
                     "success": True, "error": None}]

    monkeypatch.setattr(
        batch_export_service, "get_batch_export_service", lambda: FakeSvc()
    )
    first = await batch_export_service.run_batch_export_job(job.id)
    assert first["status"] == "completed"
    second = await batch_export_service.run_batch_export_job(job.id)
    assert second["status"] == "not_queued"  # duplicate delivery no-ops
    await db_session.refresh(job)
    assert job.status == "completed" and job.results[0]["success"] is True


# --- Export idempotency through the API ---------------------------------------

async def test_export_idempotency_key_replays_same_job(
    client, auth_headers, test_project, db_session
):
    from app.models import RenderJob, RenderPreset, RenderPresetPlatform, Timeline

    preset = RenderPreset(
        name="Idem Export", platform=RenderPresetPlatform.GENERIC,
        width=640, height=360, fps=30, video_codec="libx264",
        video_bitrate="1M", crf=28, preset="ultrafast",
        audio_codec="aac", audio_bitrate="128k", pixel_format="yuv420p",
        container="mp4", is_default=False,
    )
    timeline = Timeline(project_id=test_project.id, version_number=1, timeline_json={}, total_duration=0.0)
    db_session.add_all([preset, timeline])
    await db_session.commit()
    await db_session.refresh(preset)
    await db_session.refresh(timeline)

    url = (
        f"/api/v1/rendering/projects/{test_project.id}"
        f"/timelines/{timeline.id}/export?preset_id={preset.id}"
    )
    headers = {**auth_headers, "Idempotency-Key": f"exp-{uuid.uuid4().hex}"}
    first = await client.post(url, headers=headers)
    assert first.status_code == 202, first.text
    second = await client.post(url, headers=headers)
    assert second.status_code == 202, second.text
    assert second.json()["render_job_id"] == first.json()["render_job_id"]
    jobs = (await db_session.execute(select(RenderJob))).scalars().all()
    assert len(jobs) == 1  # retry did not create a second render job
