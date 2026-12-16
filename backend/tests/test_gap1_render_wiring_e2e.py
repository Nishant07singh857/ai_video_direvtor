"""Gap 1 E2E: API-applied effect/compositing/color/mixer must reach render.

Fails on d472315 (writers stored top-level/color_meta, compiler read only
properties/color_settings, mixer never consumed) and passes after the
canonical-properties wiring. Control = preview render before any setting;
treated = export render after applying everything through the real API.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
from pathlib import Path
from uuid import UUID

import pytest

from app.core.config import settings
from app.models import MediaAsset, RenderPreset, RenderPresetPlatform
from app.services.storage import LocalStorageService

FFMPEG = shutil.which(settings.FFMPEG_PATH or "ffmpeg")
FFPROBE = shutil.which(settings.FFPROBE_PATH or "ffprobe")
API = settings.API_V1_PREFIX


def _mean_rgb(path: Path) -> float:
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-ss", "1", "-i", str(path),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        check=True, capture_output=True,
    ).stdout
    assert raw, f"no frame extracted from {path}"
    return sum(raw) / len(raw)


def _rms_db(path: Path) -> float:
    proc = subprocess.run(
        [FFMPEG, "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    match = re.search(r"mean_volume:\s*(-?[\d.]+) dB", proc.stderr)
    assert match, proc.stderr[-500:]
    return float(match.group(1))


async def _wait(client, url, headers, key, done, timeout_steps=200):
    payload = {}
    for _ in range(timeout_steps):
        response = await client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        payload = response.json()
        if payload[key] in done:
            return payload
        await asyncio.sleep(0.25)
    raise AssertionError(f"timed out waiting for {url}: {payload}")


@pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="ffmpeg and ffprobe are required")
async def test_gap1_api_settings_change_rendered_pixels_and_audio(
    client, db_session, auth_headers, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    from video_engine.audio.speech import SpeechRecognitionStatus, TranscriptResult
    from app.services import media_analysis as ma_mod

    class _FastOfflineSpeech:
        is_available = True

        async def transcribe(self, audio_path: str, language=None, **kwargs):
            return TranscriptResult(segments=[], language="en", duration=2.0,
                                    status=SpeechRecognitionStatus.COMPLETED,
                                    model_name="offline-test")

    monkeypatch.setattr(ma_mod, "get_speech_analyzer", lambda: _FastOfflineSpeech())
    storage_module = __import__("app.services.storage", fromlist=["_local_storage"])
    monkeypatch.setattr(storage_module, "_local_storage",
                        LocalStorageService(str(tmp_path / "media")))
    monkeypatch.setattr(settings, "CELERY_ENABLED", False)
    monkeypatch.setattr(settings, "RENDER_SYNC_FALLBACK", True)

    # Solid mid-grey video + 440 Hz sine: opacity/grade/vignette must darken
    # the mean pixel value; mixer gain must drop RMS by ~18 dB (0.25 x 0.5).
    source = tmp_path / "source.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-f", "lavfi", "-i", "color=c=0x909090:size=160x90:rate=24",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
         "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(source)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    project = await client.post(f"{API}/projects", json={"name": "Gap1 E2E"},
                                headers=auth_headers)
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]

    upload = await client.post(
        f"{API}/projects/{project_id}/media",
        files={"file": ("source.mp4", source.read_bytes(), "video/mp4")},
        headers=auth_headers,
    )
    assert upload.status_code == 201, upload.text
    media_id = upload.json()["id"]
    await _wait(client, f"{API}/media/{media_id}", auth_headers,
                "status", {"ready", "failed"})
    asset = await db_session.get(MediaAsset, UUID(media_id))
    assert asset is not None and asset.status.value == "ready"

    timeline_resp = await client.post(
        f"{API}/projects/{project_id}/timelines",
        json={"name": "Gap1", "resolution_width": 160, "resolution_height": 90, "fps": 24},
        headers=auth_headers,
    )
    assert timeline_resp.status_code == 201, timeline_resp.text
    timeline_id = timeline_resp.json()["id"]

    def clip(clip_id, clip_type):
        return {
            "id": clip_id, "type": clip_type,
            "source": {"storage_key": asset.storage_key, "media_asset_id": media_id},
            "source_start": 0.0, "source_end": 2.0, "source_duration": 2.0,
            "timeline_start": 0.0, "timeline_duration": 2.0, "timeline_end": 2.0,
            "sequence_order": 0, "properties": {},
        }

    tracks = [
        {"id": "video-1", "type": "video", "track_index": 0, "clips": [clip("clip-v1", "video")]},
        {"id": "audio-1", "type": "audio", "track_index": 1, "volume": 1.0, "pan": 0.0,
         "muted": False, "solo": False, "clips": [clip("clip-a1", "audio")]},
    ]
    patched = await client.patch(
        f"{API}/projects/{project_id}/timelines/{timeline_id}",
        json={"tracks": tracks, "audio_settings": {"master_volume": 1.0}},
        headers=auth_headers,
    )
    assert patched.status_code == 200, patched.text

    for name, is_default in (("Preview (Fast)", True), ("Gap1 Export", False)):
        db_session.add(RenderPreset(
            name=name, platform=RenderPresetPlatform.CUSTOM, width=160, height=90,
            fps=24, video_codec="libx264", crf=28, preset="ultrafast",
            audio_codec="aac", audio_bitrate="96k", pixel_format="yuv420p",
            container="mp4", is_default=is_default,
        ))
    await db_session.commit()
    from sqlalchemy import select
    export_preset = (await db_session.execute(
        select(RenderPreset).where(RenderPreset.name == "Gap1 Export"))).scalar_one()

    async def render(path, body=None) -> Path:
        response = await client.post(
            f"{API}/rendering/projects/{project_id}/timelines/{timeline_id}/{path}",
            json=body, headers=auth_headers,
        )
        assert response.status_code == 202, response.text
        job = await _wait(
            client,
            f"{API}/rendering/projects/{project_id}/renders/{response.json()['render_job_id']}",
            auth_headers, "status", {"completed", "failed", "cancelled"},
        )
        assert job["status"] == "completed", job
        download = await client.get(
            f"{API}/rendering/projects/{project_id}/renders/{job['id']}/download",
            headers=auth_headers,
        )
        assert download.status_code == 200, download.text
        out = tmp_path / f"{path}-{job['id']}.mp4"
        out.write_bytes(download.content)
        return out

    control = await render("preview")
    control_mean, control_rms = _mean_rgb(control), _rms_db(control)

    # --- Apply everything through the real API surface ---
    effect = await client.post(
        f"{API}/effects/apply",
        json={"clip_id": "clip-v1", "effect_type": "vignette",
              "intensity": 1.0, "timeline_id": timeline_id},
        headers=auth_headers,
    )
    assert effect.status_code == 200, effect.text

    compositing = await client.post(
        f"{API}/compositing/blend-mode",
        json={"clip_id": "clip-v1", "blend_mode": "normal", "opacity": 0.5},
        headers=auth_headers,
    )
    assert compositing.status_code == 200, compositing.text

    color = await client.post(
        f"{API}/color/apply-preset",
        json={"timeline_id": timeline_id, "preset": "bleach_bypass"},
        headers=auth_headers,
    )
    assert color.status_code == 200, color.text

    # Mixer: same PATCH the AudioMixer UI persists (track volume + master).
    current = await client.get(
        f"{API}/projects/{project_id}/timelines/{timeline_id}", headers=auth_headers)
    assert current.status_code == 200, current.text
    timeline_json = current.json()["timeline_json"]
    # Canonical locations, before rendering even runs.
    video_clip = timeline_json["tracks"][0]["clips"][0]
    assert video_clip["properties"]["effects"][0]["type"] == "vignette"
    assert video_clip["properties"]["opacity"] == pytest.approx(0.5)
    assert "effects" not in video_clip and "opacity" not in video_clip
    assert timeline_json["color_settings"]["active_preset"] == "bleach_bypass"
    assert "color_meta" not in timeline_json

    for track in timeline_json["tracks"]:
        if track["type"] == "audio":
            track["volume"] = 0.25
    mixer = await client.patch(
        f"{API}/projects/{project_id}/timelines/{timeline_id}",
        json={"tracks": timeline_json["tracks"],
              "audio_settings": {"master_volume": 0.5, "master_muted": False}},
        headers=auth_headers,
    )
    assert mixer.status_code == 200, mixer.text

    treated = await render("export", {"preset_id": str(export_preset.id)})
    treated_mean, treated_rms = _mean_rgb(treated), _rms_db(treated)

    # Opacity 0.5 over black + vignette + bleach grade: clearly darker.
    assert treated_mean < control_mean - 15, (control_mean, treated_mean)
    # 0.25 track x 0.5 master = 0.125 gain = -18 dB; allow codec slack.
    assert treated_rms < control_rms - 10, (control_rms, treated_rms)
