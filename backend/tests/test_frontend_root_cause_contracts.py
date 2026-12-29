"""Regression contracts for the frontend root-cause audit fixes.

Covers the backend response-shape changes the UI now relies on:
utility signed downloads, review-portal decision-only feedback,
NL multi-operation apply, and the catalog-template render contract.
"""
import time
import uuid

import pytest

from app.models.phase4 import Timeline, TimelineStatus
from app.services.utility_download import (
    is_utility_output, signed_download_url, verify, with_download_url,
)


# ---------------------------------------------------------------- utility

def test_utility_signed_url_roundtrip_and_tamper(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "MEDIA_STORAGE_ROOT", str(tmp_path))
    out = tmp_path / "titles" / "card.mp4"
    out.parent.mkdir(parents=True)
    out.write_bytes(b"fake")
    assert is_utility_output(out)
    url = signed_download_url(str(out))
    assert url and url.startswith("/api/v1/utility/download?")
    from urllib.parse import parse_qs, urlparse
    q = parse_qs(urlparse(url).query)
    assert verify(q["path"][0], int(q["expires"][0]), q["sig"][0])
    # Tampered signature and expired link both fail.
    assert not verify(q["path"][0], int(q["expires"][0]), "0" * 64)
    assert not verify(q["path"][0], int(time.time()) - 10, q["sig"][0])
    # Files outside utility roots never get a URL.
    outside = tmp_path / "secret.txt"
    outside.write_text("x")
    assert signed_download_url(str(outside)) is None
    assert with_download_url({"output_path": str(out)})["download_url"] == url


@pytest.mark.asyncio
async def test_utility_download_endpoint_serves_signed_file(client, tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "MEDIA_STORAGE_ROOT", str(tmp_path))
    out = tmp_path / "dubbed" / "voice.mp4"
    out.parent.mkdir(parents=True)
    out.write_bytes(b"video-bytes")
    url = signed_download_url(str(out))
    ok = await client.get(url)
    assert ok.status_code == 200
    assert ok.content == b"video-bytes"
    bad = await client.get(url[:-4] + "0000")
    assert bad.status_code == 403


# ------------------------------------------------------------------ review

@pytest.mark.asyncio
async def test_review_decision_only_feedback(client, auth_headers, test_project):
    create = await client.post(
        f"/api/v1/collaboration/projects/{test_project.id}/review-links",
        json={"expires_in_hours": 24}, headers=auth_headers)
    assert create.status_code == 201, create.text
    token = create.json()["token"]

    # Approve with NO text: used to 422 because text was required.
    approve = await client.post(
        f"/api/v1/collaboration/review/{token}/feedback",
        json={"decision": "approved"})
    assert approve.status_code == 201, approve.text
    assert approve.json()["status"] == "approved"

    # Empty text + no decision is still rejected honestly.
    empty = await client.post(
        f"/api/v1/collaboration/review/{token}/feedback",
        json={"decision": "pending"})
    assert empty.status_code in (400, 422)

    # Portal shape: video key present (None until a render completes).
    portal = await client.get(f"/api/v1/collaboration/review/{token}")
    assert portal.status_code == 200, portal.text
    assert "video" in portal.json()


# ---------------------------------------------------------------------- NL

async def _timeline(db_session, project_id):
    tl = Timeline(
        id=uuid.uuid4(), project_id=project_id, version_number=1,
        timeline_json={
            "schema": "ai-video-director-timeline-v1", "fps": 30,
            "tracks": [{"id": "v1", "type": "video", "track_index": 0,
                        "clips": [
                            {"id": "c1", "source_start": 0.0, "source_end": 5.0,
                             "timeline_start": 0.0, "timeline_duration": 5.0},
                            {"id": "c2", "source_start": 0.0, "source_end": 5.0,
                             "timeline_start": 5.0, "timeline_duration": 5.0},
                        ]}],
            "total_duration": 10.0,
        },
        total_duration=10.0, status=TimelineStatus.DRAFT)
    db_session.add(tl)
    await db_session.commit()
    return tl


@pytest.mark.asyncio
async def test_nl_multi_operation_applies_all(client, db_session, auth_headers, test_project):
    tl = await _timeline(db_session, test_project.id)
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/timelines/{tl.id}/edits",
        json={
            "operation_type": "trim",
            "operations": [
                {"operation_type": "trim", "target_item_id": "c1",
                 "parameters": {"trim_end": 3.0}},
                {"operation_type": "trim", "target_item_id": "c2",
                 "parameters": {"trim_end": 4.0}},
            ],
        },
        headers=auth_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["applied_count"] == 2
    clips = {c["id"]: c for c in body["timeline"]["tracks"][0]["clips"]}
    assert clips["c1"]["source_end"] == 3.0
    assert clips["c2"]["source_end"] == 4.0  # second op not dropped


@pytest.mark.asyncio
async def test_nl_invalid_target_422_not_silent(client, db_session, auth_headers, test_project):
    tl = await _timeline(db_session, test_project.id)
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/timelines/{tl.id}/edits",
        json={
            "operation_type": "trim",
            "operations": [
                {"operation_type": "trim", "target_item_id": "nope",
                 "parameters": {"trim_end": 3.0}},
            ],
        },
        headers=auth_headers)
    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------- templates

def test_catalog_apply_request_render_contract():
    from app.api.templates import CatalogApplyRequest
    body = CatalogApplyRequest(
        project_id=uuid.uuid4(), media_asset_ids=[uuid.uuid4()])
    assert body.render == "export"  # Video Banao queues a render by default
    none = CatalogApplyRequest(
        project_id=uuid.uuid4(), media_asset_ids=[uuid.uuid4()], render="none")
    assert none.render == "none"
    with pytest.raises(Exception):
        CatalogApplyRequest(
            project_id=uuid.uuid4(), media_asset_ids=[uuid.uuid4()],
            render="bogus")


@pytest.mark.asyncio
async def test_queue_render_none_stamps_null_job(db_session, test_user, test_project):
    from app.api.auto_editor import queue_render_for_result
    result = {"timeline_id": str(uuid.uuid4())}
    out = await queue_render_for_result(
        db_session, test_user, test_project.id, result, "none")
    assert out["render_job_id"] is None
    assert out["render_status"] is None
