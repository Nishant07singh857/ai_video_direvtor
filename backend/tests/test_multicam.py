"""
Integration tests for Multicam API (Phase 17).
"""
import pytest
import pytest_asyncio


@pytest.mark.asyncio
async def test_create_multicam_sequence(client, auth_headers, test_project, test_media):
    """Create a multicam sequence with 2 angles."""
    resp = await client.post(
        "/api/v1/multicam/sequences",
        json={
            "project_id": str(test_project.id),
            "name": "Interview Multicam",
            "angles": [
                {"media_id": str(test_media.id), "label": "Camera A", "sync_offset": 0.0},
                {"media_id": str(test_media.id), "label": "Camera B", "sync_offset": 0.5},
            ],
            "sync_method": "manual",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "id" in data
    assert data["name"] == "Interview Multicam"
    angles = data.get("angles", [])
    assert len(angles) >= 1


@pytest.mark.asyncio
async def test_list_multicam_sequences(client, auth_headers, test_project, test_media):
    """After creating a sequence, listing returns it."""
    await client.post(
        "/api/v1/multicam/sequences",
        json={
            "project_id": str(test_project.id),
            "name": "List Test",
            "angles": [{"media_id": str(test_media.id), "label": "A", "sync_offset": 0.0}],
            "sync_method": "manual",
        },
        headers=auth_headers,
    )
    resp = await client.get(
        f"/api/v1/multicam/sequences/{test_project.id}",
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert isinstance(data, list)
    assert len(data) >= 1


@pytest.mark.asyncio
async def test_cut_to_angle(client, auth_headers, test_project, test_media):
    """Create sequence then cut to second angle at t=5.0."""
    create_resp = await client.post(
        "/api/v1/multicam/sequences",
        json={
            "project_id": str(test_project.id),
            "name": "Cut Test",
            "angles": [
                {"media_id": str(test_media.id), "label": "A", "sync_offset": 0.0},
                {"media_id": str(test_media.id), "label": "B", "sync_offset": 0.0},
            ],
            "sync_method": "manual",
        },
        headers=auth_headers,
    )
    assert create_resp.status_code == 200, create_resp.text
    seq_data = create_resp.json()
    seq_id = seq_data["id"]
    angles = seq_data.get("angles", [])
    # Need at least one angle to cut to
    assert len(angles) >= 1
    angle_b_id = angles[-1]["id"]

    cut_resp = await client.post(
        f"/api/v1/multicam/sequences/{seq_id}/cut",
        json={"angle_id": angle_b_id, "at_time": 5.0},
        headers=auth_headers,
    )
    assert cut_resp.status_code == 200, cut_resp.text
    cuts = cut_resp.json()
    assert isinstance(cuts, list)
    assert any(abs(float(c.get("at_time", 0)) - 5.0) < 0.1 for c in cuts)
