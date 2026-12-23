"""Perception (YOLO+OCR+Whisper) tests.

Real models are NEVER downloaded or run here: detectors/transcriber/frame
sampler are injected fakes at the service boundary, exactly as the
dependency-injection design intends.  The disabled/missing-dependency
paths assert the honest 501 instead of any fabricated detection.
"""
import re
import uuid
from pathlib import Path

import pytest

from app.core.config import settings
from app.main import app
from app.models import PerceptionEvent, Project, User
from app.models.analysis import TranscriptSegment, VideoShot
from app.services import perception_service
from app.services.perception_service import (
    Detection,
    PerceptionService,
    SampledFrame,
    get_perception_service,
    merge_detections,
)
from app.services.storage import get_storage_service

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "backend/alembic/versions"


class FakeObjectDetector:
    model_name = "fake-yolo"

    def detect(self, frames):
        assert frames, "sampler should supply frames"
        return [
            Detection(label="person", confidence=0.9,
                      bbox={"x_min": 0.1, "y_min": 0.1, "x_max": 0.5, "y_max": 0.9},
                      start_time=0.0, end_time=2.0, model_name=self.model_name),
            # Adjacent same-label span: must merge with the one above.
            Detection(label="person", confidence=0.8,
                      start_time=2.0, end_time=4.0, model_name=self.model_name),
            # Below the confidence threshold: must be filtered out.
            Detection(label="dog", confidence=0.05,
                      start_time=4.0, end_time=6.0, model_name=self.model_name),
        ]


class FakeOcrDetector:
    model_name = "fake-ocr"

    def detect(self, frames):
        return [
            Detection(label="ocr_text", text="EXIT", confidence=0.95,
                      start_time=0.0, end_time=2.0, model_name=self.model_name),
        ]


async def fake_transcriber(media_path):
    return [{"start": 1.0, "end": 3.5, "text": "We need to leave now.",
              "speaker_id": "speaker_1"}]


def fake_sampler(media_path, **kwargs):
    return [SampledFrame(0.0, "frame0.jpg"), SampledFrame(2.0, "frame1.jpg")]


def fake_service() -> PerceptionService:
    return PerceptionService(
        object_detector=FakeObjectDetector(),
        ocr_detector=FakeOcrDetector(),
        frame_sampler=fake_sampler,
        transcriber=fake_transcriber,
    )


@pytest.fixture
def media_file(test_media):
    path = Path(get_storage_service().get_path(test_media.storage_key))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not-a-real-video; fake sampler never reads it")
    return path


@pytest.fixture
def injected_service():
    service = fake_service()
    app.dependency_overrides[get_perception_service] = lambda: service
    try:
        yield service
    finally:
        app.dependency_overrides.pop(get_perception_service, None)


# ---------------------------------------------------------------------------
# Honest opt-in behaviour
# ---------------------------------------------------------------------------

async def test_run_returns_501_when_perception_disabled(
    client, auth_headers, test_project, test_media, media_file, monkeypatch
):
    monkeypatch.setattr(settings, "PERCEPTION_ENABLED", False)
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/perception/run",
        json={"media_asset_id": str(test_media.id)},
        headers=auth_headers,
    )
    assert resp.status_code == 501
    assert "PERCEPTION_ENABLED" in resp.json()["detail"]


async def test_run_returns_501_with_install_hint_when_deps_missing(
    client, auth_headers, test_project, test_media, media_file, monkeypatch
):
    monkeypatch.setattr(settings, "PERCEPTION_ENABLED", True)
    # Simulate ultralytics/paddleocr not being installed; no download occurs.
    monkeypatch.setattr(perception_service, "_module_available", lambda name: False)
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/perception/run",
        json={"media_asset_id": str(test_media.id), "kinds": ["object_detection"]},
        headers=auth_headers,
    )
    assert resp.status_code == 501
    assert "requirements-perception.txt" in resp.json()["detail"]


async def test_summary_is_honest_when_disabled_and_empty(
    client, auth_headers, test_project, monkeypatch
):
    monkeypatch.setattr(settings, "PERCEPTION_ENABLED", False)
    monkeypatch.setattr(settings, "TRANSCRIPTION_ENABLED", False)
    resp = await client.get(
        f"/api/v1/projects/{test_project.id}/perception/summary",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["event_count"] == 0
    assert body["perception_enabled"] is False
    assert any("PERCEPTION_ENABLED=false" in n for n in body["notes"])
    assert any("TRANSCRIPTION_ENABLED=false" in n for n in body["notes"])


# ---------------------------------------------------------------------------
# Run + events + summary with injected detectors; idempotent re-run
# ---------------------------------------------------------------------------

async def test_run_events_summary_and_idempotent_rerun(
    client, auth_headers, test_project, test_media, media_file,
    injected_service, db_session,
):
    # A shot covering the detections + a pre-existing transcript segment
    # (the same line Whisper would produce; summary must not double it).
    shot = VideoShot(
        id=uuid.uuid4(), media_asset_id=test_media.id, start_time=0.0,
        end_time=10.0, duration=10.0, shot_index=0,
        detection_method="test", confidence=1.0,
    )
    db_session.add(shot)
    db_session.add(TranscriptSegment(
        id=uuid.uuid4(), media_asset_id=test_media.id, start_time=1.0,
        end_time=3.5, text="We need to leave now.",
    ))
    await db_session.commit()

    url = f"/api/v1/projects/{test_project.id}/perception/run"
    payload = {"media_asset_id": str(test_media.id)}
    first = await client.post(url, json=payload, headers=auth_headers)
    assert first.status_code == 200, first.text
    run = first.json()["runs"][0]
    # person spans merged 0-4s, low-confidence dog filtered, 1 OCR, 1 line.
    assert run["events_created"] == {
        "object_detection": 1, "ocr_text": 1, "transcript": 1,
    }

    events_resp = await client.get(
        f"/api/v1/projects/{test_project.id}/perception/events",
        headers=auth_headers,
    )
    assert events_resp.status_code == 200
    events = events_resp.json()["events"]
    assert events_resp.json()["total"] == 3
    by_kind = {e["kind"]: e for e in events}
    person = by_kind["object_detection"]
    assert person["label"] == "person"
    assert (person["start_time"], person["end_time"]) == (0.0, 4.0)
    assert person["source"] == "yolo" and person["model_name"] == "fake-yolo"
    assert person["shot_id"] == str(shot.id)
    assert by_kind["ocr_text"]["text"] == "EXIT"
    assert by_kind["transcript"]["text"] == "We need to leave now."
    assert by_kind["transcript"]["source"] == "whisper"

    # Idempotent re-run: same counts, no duplicated rows.
    second = await client.post(url, json=payload, headers=auth_headers)
    assert second.status_code == 200
    assert second.json()["total_events_created"] == 3
    again = await client.get(
        f"/api/v1/projects/{test_project.id}/perception/events",
        headers=auth_headers,
    )
    assert again.json()["total"] == 3

    summary_resp = await client.get(
        f"/api/v1/projects/{test_project.id}/perception/summary",
        headers=auth_headers,
    )
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["event_count"] == 3  # transcript segment not double-counted
    assert summary["objects"] == {"person": 1}
    assert summary["ocr_texts"][0]["text"] == "EXIT"
    assert summary["dialogue"][0]["text"] == "We need to leave now."
    assert summary["counts_by_source"] == {"yolo": 1, "ocr": 1, "whisper": 1}
    assert len(summary["beats"]) == 1
    beat = summary["beats"][0]
    assert beat["objects"] == ["person"]
    assert beat["ocr_text"] == ["EXIT"]
    assert beat["dialogue"] == ["We need to leave now."]
    starts = [e["start_time"] for e in summary["timeline"]]
    assert starts == sorted(starts)


async def test_run_rejects_unknown_kind(
    client, auth_headers, test_project, test_media, media_file, injected_service
):
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/perception/run",
        json={"media_asset_id": str(test_media.id), "kinds": ["telepathy"]},
        headers=auth_headers,
    )
    assert resp.status_code == 422


def test_merge_detections_keeps_distant_spans_separate():
    dets = [
        Detection(label="car", confidence=0.7, start_time=0.0, end_time=2.0),
        Detection(label="car", confidence=0.9, start_time=20.0, end_time=22.0),
    ]
    merged = merge_detections(dets, gap_tolerance=3.0)
    assert [(d.start_time, d.end_time) for d in merged] == [(0.0, 2.0), (20.0, 22.0)]


# ---------------------------------------------------------------------------
# Auth + ownership
# ---------------------------------------------------------------------------

async def test_perception_requires_auth(client, test_project):
    client.cookies.clear()
    for method, suffix in (("get", "events"), ("get", "summary"), ("post", "run")):
        resp = await getattr(client, method)(
            f"/api/v1/projects/{test_project.id}/perception/{suffix}",
            **({"json": {}} if method == "post" else {}),
        )
        assert resp.status_code == 401, (suffix, resp.text)


async def test_perception_ownership_404_for_other_users_project(
    client, auth_headers, db_session
):
    from app.core.security import get_password_hash

    other = User(email="other@example.com",
                 hashed_password=get_password_hash("otherpassword"),
                 full_name="Other")
    db_session.add(other)
    await db_session.commit()
    await db_session.refresh(other)
    foreign = Project(id=uuid.uuid4(), name="Foreign", user_id=other.id)
    db_session.add(foreign)
    await db_session.commit()

    for method, suffix in (("get", "events"), ("get", "summary"), ("post", "run")):
        resp = await getattr(client, method)(
            f"/api/v1/projects/{foreign.id}/perception/{suffix}",
            headers=auth_headers,
            **({"json": {}} if method == "post" else {}),
        )
        assert resp.status_code == 404, (suffix, resp.text)


# ---------------------------------------------------------------------------
# Migration chain + optional requirements contract
# ---------------------------------------------------------------------------

def test_perception_migration_exists_and_extends_head():
    migration = VERSIONS / "a7c9e1f04b2d_add_perception_events.py"
    assert migration.is_file()
    text = migration.read_text()
    assert 'down_revision: Union[str, None] = "f6a7b8c9d0e1"' in text
    assert 'op.create_table(\n        "perception_events"' in text
    assert "op.drop_table(\"perception_events\")" in text

    revisions, downs = {}, set()
    for path in VERSIONS.glob("*.py"):
        body = path.read_text()
        rev = re.search(r'^revision(?:: str)? = ["\']([^"\']+)', body, re.M)
        down = re.search(r'^down_revision(?:: Union\[str, None\])? = ["\']([^"\']+)', body, re.M)
        if rev:
            revisions[rev.group(1)] = path.name
        if down:
            downs.add(down.group(1))
    heads = set(revisions) - downs
    assert heads == {"e5f6a7b8c9d0"}, f"expected single head, got {heads}"  # idempotency/outbox/batch-jobs migration (infra) extends composite-index head d4e5f6a7b8c9


def test_perception_deps_are_optional_not_core():
    optional = (ROOT / "backend/requirements-perception.txt").read_text()
    assert "ultralytics" in optional and "paddleocr" in optional
    core = (ROOT / "backend/requirements.txt").read_text()
    assert "ultralytics" not in core and "paddleocr" not in core
    assert settings.PERCEPTION_ENABLED is False or isinstance(
        settings.PERCEPTION_ENABLED, bool
    )


async def test_perception_event_model_roundtrip(db_session, test_project, test_media):
    event = PerceptionEvent(
        project_id=test_project.id, media_asset_id=test_media.id,
        kind="object_detection", label="person", confidence=0.5,
        bbox={"x_min": 0.0, "y_min": 0.0, "x_max": 1.0, "y_max": 1.0},
        start_time=0.0, end_time=2.0, source="manual", model_name=None,
    )
    db_session.add(event)
    await db_session.commit()
    await db_session.refresh(event)
    assert event.id is not None and event.created_at is not None
