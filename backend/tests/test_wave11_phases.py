"""Integration tests for Wave 11 Phases (15, 18, 20, 22, 26, 27, 29, 30/31, 37-40, 44, 49)."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image

from app.models.analysis import AnalysisJob, AnalysisStatus, AnalysisType
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.models.phase4 import Timeline, TimelineStatus
from app.services.storage import get_storage_service


async def _create_image_asset(db_session, project) -> MediaAsset:
    img = Image.new("RGB", (120, 80), color=(64, 128, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()

    asset_id = uuid.uuid4()
    storage_key = f"projects/{project.id}/{asset_id}.png"
    get_storage_service().save(storage_key, io.BytesIO(data))

    asset = MediaAsset(
        id=asset_id,
        project_id=project.id,
        original_filename="test_frame.png",
        storage_key=storage_key,
        media_type=MediaType.IMAGE,
        mime_type="image/png",
        file_size=len(data),
        checksum=hashlib.sha256(data).hexdigest(),
        width=120,
        height=80,
        status=MediaStatus.READY,
    )
    db_session.add(asset)
    await db_session.commit()
    await db_session.refresh(asset)
    return asset


async def _create_timeline(db_session, project, asset: MediaAsset) -> Timeline:
    tl = Timeline(
        id=uuid.uuid4(),
        project_id=project.id,
        version_number=1,
        timeline_json={
            "schema": "ai-video-director-timeline-v1",
            "fps": 30,
            "tracks": [
                {
                    "id": "video-1",
                    "type": "video",
                    "track_index": 0,
                    "clips": [
                        {
                            "id": "clip-1",
                            "type": "video",
                            "source": {"media_asset_id": str(asset.id), "storage_key": asset.storage_key},
                            "source_start": 0.0,
                            "source_end": 4.0,
                            "timeline_start": 0.0,
                            "timeline_duration": 4.0,
                        }
                    ],
                }
            ],
            "total_duration": 4.0,
        },
        total_duration=4.0,
        status=TimelineStatus.DRAFT,
    )
    db_session.add(tl)
    await db_session.commit()
    await db_session.refresh(tl)
    return tl


@pytest.mark.asyncio
async def test_phase20_media_management_bins_tags_markers(client, auth_headers, test_project, db_session):
    asset = await _create_image_asset(db_session, test_project)

    b_resp = await client.post(
        f"/api/v1/media-management/projects/{test_project.id}/bins",
        json={"name": "Selects"},
        headers=auth_headers,
    )
    assert b_resp.status_code == 201, b_resp.text
    bin_id = b_resp.json()["id"]

    link_resp = await client.post(
        f"/api/v1/media-management/projects/{test_project.id}/bins/{bin_id}/assets",
        json={"media_id": str(asset.id)},
        headers=auth_headers,
    )
    assert link_resp.status_code == 200

    tag_resp = await client.post(
        f"/api/v1/media-management/assets/{asset.id}/tags",
        json={"name": "HeroShot"},
        headers=auth_headers,
    )
    assert tag_resp.status_code == 200
    assert "heroshot" in tag_resp.json()["tags"]

    mk_resp = await client.post(
        f"/api/v1/media-management/assets/{asset.id}/markers",
        json={"timestamp": 1.5, "name": "Cue point", "color": "blue"},
        headers=auth_headers,
    )
    assert mk_resp.status_code == 201

    ov_resp = await client.get(
        f"/api/v1/media-management/projects/{test_project.id}/overview",
        headers=auth_headers,
    )
    assert ov_resp.status_code == 200
    ov = ov_resp.json()
    assert str(asset.id) in ov["bins"][0]["media_ids"]
    assert "heroshot" in ov["tags_by_asset"][str(asset.id)]
    assert ov["markers_by_asset"][str(asset.id)][0]["name"] == "Cue point"


@pytest.mark.asyncio
async def test_phase15_image_adjust_and_ken_burns(client, auth_headers, test_project, db_session):
    asset = await _create_image_asset(db_session, test_project)
    tl = await _create_timeline(db_session, test_project, asset)

    adj_resp = await client.post(
        "/api/v1/image-editing/adjust",
        json={
            "media_id": str(asset.id),
            "brightness": 1.2,
            "contrast": 1.1,
            "rotate": 90,
            "preset": "grayscale",
        },
        headers=auth_headers,
    )
    assert adj_resp.status_code == 200, adj_resp.text
    adj = adj_resp.json()
    assert adj["media_id"] is not None
    # 120x80 rotated 90 deg becomes 80x120
    assert adj["width"] == 80 and adj["height"] == 120

    kb_resp = await client.post(
        "/api/v1/image-editing/ken-burns",
        json={
            "timeline_id": str(tl.id),
            "media_asset_id": str(asset.id),
            "track_item_id": "img-1",
            "duration": 5.0,
            "start_zoom": 100,
            "end_zoom": 140,
            "pan_direction": "top-right",
        },
        headers=auth_headers,
    )
    assert kb_resp.status_code == 200, kb_resp.text
    assert kb_resp.json()["zoom_end"] == pytest.approx(1.4)

    list_resp = await client.get(
        f"/api/v1/image-editing/timelines/{tl.id}/ken-burns",
        headers=auth_headers,
    )
    assert list_resp.status_code == 200
    assert len(list_resp.json()["entries"]) == 1


@pytest.mark.asyncio
async def test_phase22_interchange_export_and_import_roundtrip(client, auth_headers, test_project, db_session):
    asset = await _create_image_asset(db_session, test_project)
    tl = await _create_timeline(db_session, test_project, asset)

    edl_res = await client.get(
        f"/api/v1/interchange/timelines/{tl.id}/export?format=edl",
        headers=auth_headers,
    )
    assert edl_res.status_code == 200
    edl_text = edl_res.json()["content"]
    assert "FCM: NON-DROP FRAME" in edl_text
    assert "FROM CLIP NAME: test_frame.png" in edl_text

    xml_res = await client.get(
        f"/api/v1/interchange/timelines/{tl.id}/export?format=fcpxml",
        headers=auth_headers,
    )
    assert xml_res.status_code == 200
    root = ET.fromstring(xml_res.json()["content"])
    assert root.tag == "fcpxml"

    otio_res = await client.get(
        f"/api/v1/interchange/timelines/{tl.id}/export?format=otio",
        headers=auth_headers,
    )
    assert otio_res.status_code == 200
    otio_doc = json.loads(otio_res.json()["content"])
    assert otio_doc["OTIO_SCHEMA"] == "Timeline.1"

    aaf_res = await client.get(
        f"/api/v1/interchange/timelines/{tl.id}/export?format=aaf",
        headers=auth_headers,
    )
    assert aaf_res.status_code == 400

    imp_edl = await client.post(
        f"/api/v1/interchange/projects/{test_project.id}/import",
        json={"format": "edl", "content": edl_text, "fps": 30},
        headers=auth_headers,
    )
    assert imp_edl.status_code == 200, imp_edl.text
    assert imp_edl.json()["version_number"] == 2

    imp_otio = await client.post(
        f"/api/v1/interchange/projects/{test_project.id}/import",
        json={"format": "otio", "content": otio_res.json()["content"], "fps": 30},
        headers=auth_headers,
    )
    assert imp_otio.status_code == 200, imp_otio.text
    assert imp_otio.json()["version_number"] == 3


@pytest.mark.asyncio
async def test_phase18_screenplay_parse_and_take_linking(client, auth_headers, test_project, db_session):
    asset = await _create_image_asset(db_session, test_project)
    script = (
        "Title: Launch Trailer\n"
        "Author: Director\n\n"
        "INT. STUDIO - NIGHT\n"
        "ALICE\n"
        "(smiling)\n"
        "Rolling camera one!\n"
    )
    parse_resp = await client.post(
        "/api/v1/screenplay/parse",
        json={"project_id": str(test_project.id), "script_text": script},
        headers=auth_headers,
    )
    assert parse_resp.status_code == 201, parse_resp.text
    sp_id = parse_resp.json()["id"]
    assert parse_resp.json()["scenes_count"] == 1
    assert parse_resp.json()["dialogue_count"] == 1

    get_resp = await client.get(f"/api/v1/screenplay/{sp_id}", headers=auth_headers)
    assert get_resp.status_code == 200
    sp = get_resp.json()
    scene_id = sp["scenes"][0]["id"]
    assert sp["scenes"][0]["dialogue"][0]["character"] == "ALICE"

    tk_resp = await client.post(
        f"/api/v1/screenplay/scenes/{scene_id}/takes",
        json={"media_asset_id": str(asset.id), "take_number": 2, "is_circle_take": True},
        headers=auth_headers,
    )
    assert tk_resp.status_code == 201

    sl_resp = await client.post(
        f"/api/v1/screenplay/{sp_id}/generate-shotlist",
        headers=auth_headers,
    )
    assert sl_resp.status_code == 200
    assert len(sl_resp.json()["shotlist"]) >= 2


@pytest.mark.asyncio
async def test_phase31_review_links_and_public_approval(client, auth_headers, test_project):
    create_resp = await client.post(
        f"/api/v1/collaboration/projects/{test_project.id}/review-links",
        json={"password": "secret123", "expires_in_hours": 24},
        headers=auth_headers,
    )
    assert create_resp.status_code == 201, create_resp.text
    token = create_resp.json()["token"]

    unauth_get = await client.get(f"/api/v1/collaboration/review/{token}")
    assert unauth_get.status_code == 401

    ok_get = await client.get(
        f"/api/v1/collaboration/review/{token}",
        headers={"X-Review-Password": "secret123"},
    )
    assert ok_get.status_code == 200
    assert ok_get.json()["project"]["name"] == "Test Project"

    fb_resp = await client.post(
        f"/api/v1/collaboration/review/{token}/feedback",
        json={"text": "Looks great, approved!", "timestamp_seconds": 2.5, "decision": "approved", "password": "secret123"},
    )
    assert fb_resp.status_code == 201
    assert fb_resp.json()["status"] == "approved"

    del_resp = await client.delete(
        f"/api/v1/collaboration/projects/{test_project.id}/review-links/{token}",
        headers=auth_headers,
    )
    assert del_resp.status_code == 204


@pytest.mark.asyncio
async def test_security_observability_privacy_dataset_registry_backup(
    client, auth_headers, test_project, db_session, test_user, tmp_path, monkeypatch
):
    # Auth required on previously open endpoints + security/trace headers present
    err_unauth = await client.get("/api/v1/errors")
    assert err_unauth.status_code == 401
    assert "x-request-id" in err_unauth.headers
    assert err_unauth.headers.get("x-content-type-options") == "nosniff"

    prov_unauth = await client.get("/api/v1/ai-provider/status")
    assert prov_unauth.status_code == 401

    prov_ok = await client.get("/api/v1/ai-provider/status", headers=auth_headers)
    assert prov_ok.status_code == 200
    assert "provider" in prov_ok.json()

    # Privacy gate blocks dataset extract until user explicitly opts in
    blocked = await client.post("/api/v1/dataset-builder/extract", headers=auth_headers)
    assert blocked.status_code == 403

    opt_in = await client.put(
        "/api/v1/privacy/settings",
        json={"ai_training_opt_in": True, "retention_days": 180},
        headers=auth_headers,
    )
    assert opt_in.status_code == 200
    assert opt_in.json()["ai_training_opt_in"] is True

    ext_ok = await client.post("/api/v1/dataset-builder/extract", headers=auth_headers)
    assert ext_ok.status_code == 200

    gdpr = await client.get("/api/v1/privacy/export", headers=auth_headers)
    assert gdpr.status_code == 200
    assert gdpr.json()["user"]["email"] == "test@example.com"

    # ModelRegistry pipeline rejects empty dataset cleanly, then trains on real JSONL samples
    from app.api import model_training as mt_api
    import json as _json
    ds_dir = tmp_path / "wave11_datasets"
    ds_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mt_api.trainer, "dataset_path", ds_dir)

    empty_res = await client.post("/api/v1/model-training/run_pipeline", json={"model_type": "CRITIC"}, headers=auth_headers)
    assert empty_res.status_code == 400

    samples = [
        {"clip_count": 8, "avg_shot_duration": 2.0, "motion_score": 0.7, "audio_energy": 0.65, "pacing_variance": 0.2, "error_penalty": 0.05, "target_score": 0.88},
        {"clip_count": 12, "avg_shot_duration": 1.6, "motion_score": 0.8, "audio_energy": 0.72, "pacing_variance": 0.18, "error_penalty": 0.04, "target_score": 0.91},
        {"clip_count": 4, "avg_shot_duration": 5.0, "motion_score": 0.3, "audio_energy": 0.35, "pacing_variance": 0.45, "error_penalty": 0.35, "target_score": 0.57},
        {"clip_count": 3, "avg_shot_duration": 7.0, "motion_score": 0.2, "audio_energy": 0.25, "pacing_variance": 0.6, "error_penalty": 0.6, "target_score": 0.40},
        {"clip_count": 10, "avg_shot_duration": 2.2, "motion_score": 0.65, "audio_energy": 0.6, "pacing_variance": 0.22, "error_penalty": 0.1, "target_score": 0.82},
        {"clip_count": 6, "avg_shot_duration": 3.2, "motion_score": 0.5, "audio_energy": 0.48, "pacing_variance": 0.3, "error_penalty": 0.2, "target_score": 0.71},
    ]
    (ds_dir / "critic_train.jsonl").write_text("\n".join(_json.dumps(s) for s in samples), encoding="utf-8")

    run_res = await client.post("/api/v1/model-training/run_pipeline", json={"model_type": "CRITIC", "dataset_filename": "critic_train.jsonl"}, headers=auth_headers)
    assert run_res.status_code == 200
    model_id = run_res.json()["model"]["model_id"]

    promo = await client.post(f"/api/v1/model-training/models/{model_id}/promote", headers=auth_headers)
    assert promo.status_code == 200
    assert promo.json()["model"]["status"] == "PRODUCTION"

    # Monitoring + Stale job recovery + Project Backup/Restore
    # Admin endpoints are superuser-gated; elevate the test user.
    test_user.is_superuser = True
    db_session.add(test_user)
    await db_session.commit()
    prom_res = await client.get("/api/v1/admin/system/metrics/prometheus", headers=auth_headers)
    assert prom_res.status_code == 200
    assert "api_requests_total" in prom_res.text

    # Create stale AnalysisJob past cutoff and verify recovery clears it
    asset = await _create_image_asset(db_session, test_project)
    await _create_timeline(db_session, test_project, asset)
    stale_analysis = AnalysisJob(
        id=uuid.uuid4(),
        media_asset_id=asset.id,
        analysis_type=AnalysisType.SCENE_DETECTION,
        status=AnalysisStatus.RUNNING,
        updated_at=datetime.now(UTC) - timedelta(hours=2),
    )
    db_session.add(stale_analysis)
    await db_session.commit()

    rec_res = await client.post("/api/v1/admin/system/recover?stale_minutes=30", headers=auth_headers)
    assert rec_res.status_code == 200
    assert rec_res.json()["recovered_analysis_jobs"] >= 1

    bak_res = await client.post(
        f"/api/v1/admin/system/projects/{test_project.id}/backup",
        headers=auth_headers,
    )
    assert bak_res.status_code == 200, bak_res.text
    bak_info = bak_res.json()
    from pathlib import Path as _P
    from app.core.config import settings as _settings
    assert "path" not in bak_info
    assert zipfile.is_zipfile(_P(_settings.BACKUPS_ROOT) / bak_info["filename"])
    assert bak_info["timelines_backed_up"] >= 1

    res_resp = await client.post(
        f"/api/v1/admin/system/projects/{test_project.id}/restore",
        json={"filename": bak_info["filename"]},
        headers=auth_headers,
    )
    assert res_resp.status_code == 200
    assert res_resp.json()["timelines_restored"] >= 1
