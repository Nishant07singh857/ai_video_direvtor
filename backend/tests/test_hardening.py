"""
Integration tests for Project Versions API (Phase 21) and Error Events API (Phase 25).
"""
import pytest


# ─── Project Versions ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_version_snapshot(client, auth_headers, test_project, test_timeline):
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/versions",
        json={"label": "Before color grade", "timeline_id": str(test_timeline.id)},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["version_number"] >= 1
    assert data.get("label") == "Before color grade"
    assert "version_id" in data


@pytest.mark.asyncio
async def test_list_versions(client, auth_headers, test_project, test_timeline):
    for label in ["v1", "v2"]:
        await client.post(
            f"/api/v1/projects/{test_project.id}/versions",
            json={"label": label, "timeline_id": str(test_timeline.id)},
            headers=auth_headers,
        )
    resp = await client.get(
        f"/api/v1/projects/{test_project.id}/versions",
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    versions = resp.json()
    assert isinstance(versions, list)
    assert len(versions) >= 2


@pytest.mark.asyncio
async def test_restore_version(client, auth_headers, test_project, test_timeline):
    create_resp = await client.post(
        f"/api/v1/projects/{test_project.id}/versions",
        json={"label": "Restore Test", "timeline_id": str(test_timeline.id)},
        headers=auth_headers,
    )
    assert create_resp.status_code == 200, create_resp.text
    version_id = create_resp.json()["version_id"]

    restore_resp = await client.post(
        f"/api/v1/projects/{test_project.id}/versions/{version_id}/restore",
        headers=auth_headers,
    )
    assert restore_resp.status_code == 200, restore_resp.text
    result = restore_resp.json()
    assert result.get("restored") is True


# ─── Error Events API ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_log_error_event(client, auth_headers):
    resp = await client.post(
        "/api/v1/errors",
        json={
            "error_type": "render_failure",
            "message": "FFmpeg segfault on clip 3",
            "context_json": {"clip_id": "abc123", "filter": "xfade"},
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "id" in data
    assert data["message"] == "FFmpeg segfault on clip 3"


@pytest.mark.asyncio
async def test_list_error_events(client, auth_headers):
    await client.post(
        "/api/v1/errors",
        json={"error_type": "api_error", "message": "Timeout on whisper"},
        headers=auth_headers,
    )
    resp = await client.get("/api/v1/errors", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert isinstance(data, list)
    assert len(data) >= 1


@pytest.mark.asyncio
async def test_resolve_error_event(client, auth_headers):
    create_resp = await client.post(
        "/api/v1/errors",
        json={"error_type": "render_failure", "message": "Resolve test"},
        headers=auth_headers,
    )
    assert create_resp.status_code == 200
    event_id = create_resp.json()["id"]

    resp = await client.post(f"/api/v1/errors/{event_id}/resolved", headers=auth_headers)
    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_error_stats(client, auth_headers):
    resp = await client.get("/api/v1/errors/stats", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert isinstance(data, dict)


@pytest.mark.asyncio
async def test_suggest_fix(client, auth_headers):
    resp = await client.post(
        "/api/v1/errors/suggest-fix",
        json={"error_type": "render_failure", "error_msg": "Invalid filter chain"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "suggestion" in data
    assert isinstance(data["suggestion"], str)
    assert len(data["suggestion"]) > 0


# ─── Health endpoint ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health_rich(client):
    resp = await client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("healthy", "degraded")
    assert "checks" in data
    assert "database" in data["checks"]
    assert "disk" in data["checks"]
    assert "ffmpeg" in data["checks"]
