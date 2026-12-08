"""Integration tests for Wave 13 Phases (19 Cinematic Reasoning, 28 Video Intelligence, 30 WS Hub, 39 Cookie/RBAC)."""

from __future__ import annotations

import uuid

import pytest
from PIL import Image, ImageDraw

from app.api.collaboration import CollaborationHub
from app.models.phase4 import Timeline, TimelineStatus
from app.services.video_intelligence import VideoIntelligenceService


@pytest.mark.asyncio
async def test_phase19_cinematic_reasoning_and_auto_apply(client, auth_headers, test_project, db_session):
    asset_id = str(uuid.uuid4())
    tl = Timeline(
        id=uuid.uuid4(),
        project_id=test_project.id,
        version_number=1,
        timeline_json={
            "schema": "ai-video-director-timeline-v1",
            "fps": 30,
            "tracks": [
                {
                    "id": "v1",
                    "type": "video",
                    "track_index": 0,
                    "clips": [
                        {
                            "id": "c1",
                            "source": {"media_asset_id": asset_id, "storage_key": "same.mp4"},
                            "source_start": 0.0,
                            "source_end": 3.0,
                            "timeline_start": 0.0,
                            "timeline_duration": 3.0,
                            "properties": {"shot_scale": "Medium Shot"},
                        },
                        {
                            "id": "c2",
                            "source": {"media_asset_id": asset_id, "storage_key": "same.mp4"},
                            "source_start": 4.0,
                            "source_end": 7.0,
                            "timeline_start": 3.0,
                            "timeline_duration": 3.0,
                            "properties": {"shot_scale": "Medium Shot"},
                        },
                    ],
                }
            ],
            "total_duration": 6.0,
        },
        total_duration=6.0,
        status=TimelineStatus.DRAFT,
    )
    db_session.add(tl)
    await db_session.commit()

    rev = await client.post(
        f"/api/v1/projects/{test_project.id}/ai-director/cinematic-review",
        json={"timeline_id": str(tl.id), "auto_apply": False},
        headers=auth_headers,
    )
    assert rev.status_code == 200, rev.text
    data = rev.json()
    assert len(data["jump_cut_warnings"]) == 1
    assert "arc_analysis" in data
    assert len(data["audio_bridge_opportunities"]) >= 1

    applied = await client.post(
        f"/api/v1/projects/{test_project.id}/ai-director/cinematic-review",
        json={"timeline_id": str(tl.id), "auto_apply": True},
        headers=auth_headers,
    )
    assert applied.status_code == 200
    assert applied.json()["timeline_updated"] is True
    assert applied.json()["version_number"] == 2

    await db_session.refresh(tl)
    c2_props = tl.timeline_json["tracks"][0]["clips"][1]["properties"]
    assert c2_props["scale"] == 1.2
    assert c2_props["audio_lead_in_sec"] == 0.4


def test_phase28_video_intelligence_embeddings_and_shot_scale(tmp_path):
    svc = VideoIntelligenceService(embedding_dim=256)

    # Frame A: mostly uniform blue -> lower edge concentration -> Wide Shot
    img_a = Image.new("RGB", (128, 128), color=(30, 80, 180))
    path_a = tmp_path / "frame_a.png"
    img_a.save(path_a)

    # Frame B: high contrast busy center subject -> Close-Up
    img_b = Image.new("RGB", (128, 128), color=(20, 20, 20))
    draw = ImageDraw.Draw(img_b)
    for x in range(44, 84, 4):
        draw.line([(x, 44), (84 - (x - 44), 84)], fill=(255, 220, 40), width=2)
    path_b = tmp_path / "frame_b.png"
    img_b.save(path_b)

    emb_a = svc.compute_frame_embedding(str(path_a))
    emb_b = svc.compute_frame_embedding(str(path_b))
    assert len(emb_a) == 256
    assert svc.cosine_similarity(emb_a, emb_a) == pytest.approx(1.0, abs=1e-4)
    assert svc.cosine_similarity(emb_a, emb_b) < 0.99

    scale_b = svc.classify_shot_scale(str(path_b))
    assert scale_b["center_focus_ratio"] >= 1.35
    assert scale_b["shot_type"] == "Close-Up"


@pytest.mark.asyncio
async def test_phase30_collaboration_websocket_hub():
    class _FakeWS:
        def __init__(self):
            self.accepted = False
            self.sent = []

        async def accept(self):
            self.accepted = True

        async def send_json(self, data):
            self.sent.append(data)

    hub = CollaborationHub()
    ws1 = _FakeWS()
    ws2 = _FakeWS()
    await hub.connect("proj-1", ws1)
    await hub.connect("proj-1", ws2)
    assert hub.peer_count("proj-1") == 2

    await hub.broadcast("proj-1", {"type": "cursor", "position_seconds": 4.2})
    assert any(m.get("type") == "cursor" and m.get("position_seconds") == 4.2 for m in ws1.sent)
    assert any(m.get("type") == "cursor" and m.get("position_seconds") == 4.2 for m in ws2.sent)

    hub.disconnect("proj-1", ws1)
    assert hub.peer_count("proj-1") == 1


@pytest.mark.asyncio
async def test_phase39_httponly_cookie_auth_logout_and_superuser_rbac(client, test_user, db_session):
    # Login sets HttpOnly cookie in addition to returning Bearer token
    login_resp = await client.post(
        "/api/v1/auth/login",
        data={"username": test_user.email, "password": "testpassword"},
    )
    assert login_resp.status_code == 200
    assert "access_token" in login_resp.cookies

    # Cookie-only request to /auth/me works automatically using Set-Cookie jar without Authorization header
    me_cookie = await client.get("/api/v1/auth/me")
    assert me_cookie.status_code == 200
    assert me_cookie.json()["email"] == test_user.email

    # Non-superuser is blocked (403) from superuser audit log
    forbidden = await client.get("/api/v1/admin/system/audit-log")
    assert forbidden.status_code == 403

    # Elevate user and confirm 200
    test_user.is_superuser = True
    await db_session.commit()
    ok_audit = await client.get("/api/v1/admin/system/audit-log")
    assert ok_audit.status_code == 200
    assert "events" in ok_audit.json()

    # Cookie-authenticated state change without CSRF token is rejected
    no_csrf = await client.post("/api/v1/auth/logout")
    assert no_csrf.status_code == 403

    csrf_token = login_resp.cookies.get("csrf_token")
    assert csrf_token
    bearer_token = login_resp.json()["access_token"]

    logout_resp = await client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert logout_resp.status_code == 200
    me_after = await client.get("/api/v1/auth/me")
    assert me_after.status_code == 401
    # Even the previously returned Bearer JWT must be rejected due to JTI revocation
    bearer_replay = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {bearer_token}"},
    )
    assert bearer_replay.status_code == 401
