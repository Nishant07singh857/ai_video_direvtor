"""Contract tests for GET /integrations/status + BLENDER_PATH resolution.

Boundary labelling: the GPU encoder probe is monkeypatched at the
rendering-module boundary (no GPU in CI); settings are flipped in-process.
These tests prove the *reporting* is honest and secret-free -- they do not
prove any live LLM/S3/GPU/Blender system works (docs/INTEGRATIONS.md).
"""

from __future__ import annotations

import pytest

from app.core.config import settings

GPU_NONE = {"hardware_encoders": {"nvenc": False, "qsv": False,
                                  "amf": False, "videotoolbox": False}}
GPU_NVENC = {"hardware_encoders": {"nvenc": True, "qsv": False,
                                   "amf": False, "videotoolbox": False}}


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    monkeypatch.setattr(settings, "LLM_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_API_URL", None)
    monkeypatch.setattr(settings, "LLM_MODEL", "")
    monkeypatch.setattr(settings, "PERCEPTION_ENABLED", False)
    monkeypatch.setattr(settings, "TRANSCRIPTION_ENABLED", False)
    monkeypatch.setattr(settings, "STORAGE_PROVIDER", "local")
    monkeypatch.setattr(settings, "BLENDER_PATH", "/nonexistent/blender")
    monkeypatch.setattr(settings, "CELERY_ENABLED", False)
    monkeypatch.setattr("app.api.rendering._probe_ffmpeg_encoders",
                        lambda: GPU_NONE)


async def test_status_requires_auth(client):
    resp = await client.get("/api/v1/integrations/status")
    assert resp.status_code in (401, 403)


async def test_status_honest_defaults(client, auth_headers):
    resp = await client.get("/api/v1/integrations/status",
                            headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    ints = body["integrations"]
    assert ints["llm"]["status"] == "disabled"
    assert ints["perception"]["status"] == "disabled"
    assert ints["transcription"]["status"] == "disabled"
    assert ints["storage"] == {**ints["storage"], "provider": "local",
                               "status": "available"}
    assert ints["gpu_encoding"]["status"] == "unavailable"
    assert ints["gpu_encoding"]["fallback_encoder"] == "libx264"
    assert ints["blender"]["status"] == "unavailable"
    assert ints["music"]["mode"] == "user_upload_only"
    assert ints["music"]["generated"] is False
    assert ints["three_d_character_generation"]["status"] == "not_supported"
    assert ints["redis_celery"]["status"] == "disabled"
    for entry in ints.values():
        assert entry["setup"].startswith("docs/INTEGRATIONS.md#")
        assert entry["detail"]


async def test_status_llm_configured_never_leaks_key(
        client, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "LLM_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_API_URL", "https://provider.example/v1")
    monkeypatch.setattr(settings, "LLM_MODEL", "some-model")
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-secret-do-not-leak")
    resp = await client.get("/api/v1/integrations/status",
                            headers=auth_headers)
    assert resp.status_code == 200
    assert "sk-secret-do-not-leak" not in resp.text
    assert "provider.example" not in resp.text
    llm = resp.json()["integrations"]["llm"]
    assert llm["status"] == "available" and llm["model"] == "some-model"


async def test_status_llm_enabled_but_incomplete(client, auth_headers,
                                                 monkeypatch):
    monkeypatch.setattr(settings, "LLM_ENABLED", True)
    resp = await client.get("/api/v1/integrations/status",
                            headers=auth_headers)
    assert resp.json()["integrations"]["llm"]["status"] == "not_configured"


async def test_status_s3_incomplete_and_gpu_probe_boundary(
        client, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_PROVIDER", "s3")
    monkeypatch.setattr(settings, "S3_BUCKET", None)
    monkeypatch.setattr(settings, "S3_ACCESS_KEY", None)
    monkeypatch.setattr(settings, "S3_SECRET_KEY", None)
    for var in ("AWS_S3_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(var, raising=False)
    # Mock at the probe boundary only: proves reporting, not a real NVENC.
    monkeypatch.setattr("app.api.rendering._probe_ffmpeg_encoders",
                        lambda: GPU_NVENC)
    resp = await client.get("/api/v1/integrations/status",
                            headers=auth_headers)
    ints = resp.json()["integrations"]
    assert ints["storage"]["status"] == "not_configured"
    assert ints["gpu_encoding"]["status"] == "available"
    assert ints["gpu_encoding"]["usable_encoders"] == ["nvenc"]


def test_blender_path_resolution(monkeypatch):
    from app.services.auto_editor_service import blender_status, resolve_blender
    monkeypatch.setattr(settings, "BLENDER_PATH", "/bin/true")
    assert resolve_blender() == "/bin/true"
    status = blender_status()
    assert status["available"] is True
    assert status["configured_via"] == "BLENDER_PATH"
    monkeypatch.setattr(settings, "BLENDER_PATH", "/nonexistent/blender")
    assert resolve_blender() is None
    assert "BLENDER_PATH set hai" in blender_status()["note"]
