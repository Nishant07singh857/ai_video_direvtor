"""Regression tests for E2E FAILs 6-7 (2026-12-21 report).

6. ``storage_key`` missing from the media API response, so a clip built by
   raw PATCH (media_asset_id only) failed render validation with
   "clip ... has no source storage key". Fixed both ways: the
   owner-authenticated media response now exposes ``storage_key``, and
   preview/export resolve a missing key server-side from the
   project-owned asset.
7. Preview of a vertical timeline rendered landscape 640x360
   (letterboxed). Preview settings now preserve timeline aspect:
   1080x1920 -> 360x640, landscape stays 640x360.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.models.media import MediaAsset, MediaStatus, MediaType
from app.models.phase4 import Timeline
from app.models.rendering import RenderPreset, RenderPresetPlatform
from app.schemas import MediaAssetResponse
from video_engine.rendering.preview import get_preview_settings, timeline_preview_dimensions

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


# ---------------------------------------------------------------- FAIL 6 --

def test_media_asset_response_schema_exposes_storage_key():
    assert "storage_key" in MediaAssetResponse.model_fields


@pytest.mark.asyncio
async def test_media_response_contains_storage_key_for_owner(client, auth_headers, test_media):
    resp = await client.get(f"/api/v1/media/{test_media.id}", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["storage_key"] == test_media.storage_key

    listed = await client.get(
        f"/api/v1/projects/{test_media.project_id}/media", headers=auth_headers
    )
    assert listed.status_code == 200, listed.text
    keys = [a["storage_key"] for a in listed.json()["media_assets"]]
    assert test_media.storage_key in keys


@pytest.mark.asyncio
async def test_media_response_storage_key_not_public(client, test_media):
    """No auth -> no media payload (storage_key never leaks anonymously)."""
    resp = await client.get(f"/api/v1/media/{test_media.id}")
    assert resp.status_code == 401
    assert test_media.storage_key not in resp.text


# ---------------------------------------------------------------- FAIL 7 --

@pytest.mark.parametrize(
    "timeline_json,expected",
    [
        ({"resolution_width": 1080, "resolution_height": 1920}, (360, 640)),
        ({"resolution_width": 720, "resolution_height": 1280}, (360, 640)),
        ({"resolution_width": 1920, "resolution_height": 1080}, (640, 360)),
        ({"resolution_width": 1080, "resolution_height": 1080}, (640, 640)),
        ({"output_settings": {"width": 1080, "height": 1920}}, (360, 640)),
        ({"resolution": {"width": 1080, "height": 1920}}, (360, 640)),
        ({"resolution": [1080, 1920]}, (360, 640)),
        ({"resolution": "1080x1920"}, (360, 640)),
        ({"aspect_ratio": "9:16"}, (360, 640)),
        ({"aspect_ratio": "16:9"}, (640, 360)),
    ],
)
def test_preview_dimensions_preserve_timeline_aspect(timeline_json, expected):
    assert timeline_preview_dimensions(timeline_json) == expected
    settings = get_preview_settings(timeline_json)
    assert (settings.width, settings.height) == expected


def test_preview_dimensions_default_and_even():
    assert timeline_preview_dimensions({}) is None
    assert timeline_preview_dimensions(None) is None
    default = get_preview_settings()
    assert (default.width, default.height) == (640, 360)
    # Odd source dims still yield even (yuv420p-safe) preview dims.
    width, height = timeline_preview_dimensions(
        {"resolution_width": 719, "resolution_height": 1279}
    )
    assert width % 2 == 0 and height % 2 == 0
    assert height > width  # still vertical


# ------------------------------------------------------- FAILs 6+7 render --

@pytest.mark.asyncio
@pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="ffmpeg and ffprobe are required")
async def test_raw_patch_clip_without_storage_key_renders_vertical_preview(
    db_session, test_project, tmp_path, monkeypatch
):
    """End-to-end: clip with only media_asset_id (raw PATCH shape) on a
    1080x1920 timeline previews successfully at 360x640 (ffprobe)."""
    from app.services.preview_service import PreviewService
    from app.services.storage import LocalStorageService

    storage_mod = __import__("app.services.storage", fromlist=["_local_storage"])
    isolated = LocalStorageService(str(tmp_path / "media"))
    monkeypatch.setattr(storage_mod, "_local_storage", isolated)

    src_key = f"projects/{test_project.id}/vertical.mp4"
    src_path = Path(isolated.get_path(src_key))
    src_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            FFMPEG, "-y",
            "-f", "lavfi", "-i", "testsrc2=size=180x320:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000",
            "-t", "1.0", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(src_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    asset = MediaAsset(
        project_id=test_project.id,
        original_filename="vertical.mp4",
        storage_key=src_key,
        mime_type="video/mp4",
        checksum="vertical-preview-chk",
        media_type=MediaType.VIDEO,
        status=MediaStatus.READY,
        duration=1.0,
        width=180,
        height=320,
        file_size=src_path.stat().st_size,
    )
    db_session.add(asset)
    db_session.add(
        RenderPreset(
            name="Preview (Fast)",
            platform=RenderPresetPlatform.CUSTOM,
            width=640,
            height=360,
            fps=24,
            video_codec="libx264",
            crf=35,
            preset="ultrafast",
            audio_codec="aac",
            audio_bitrate="64k",
            pixel_format="yuv420p",
            container="mp4",
            is_default=True,
        )
    )
    await db_session.commit()
    await db_session.refresh(asset)

    # Raw-PATCH shape: no storage_key anywhere, only media_asset_id.
    tl = Timeline(
        project_id=test_project.id,
        timeline_json={
            "resolution_width": 1080,
            "resolution_height": 1920,
            "total_duration": 1.0,
            "tracks": [
                {
                    "id": "v1",
                    "type": "video",
                    "track_index": 0,
                    "clips": [
                        {
                            "id": "raw-clip-1",
                            "media_asset_id": str(asset.id),
                            "source": {"media_asset_id": str(asset.id)},
                            "source_start": 0.0,
                            "source_end": 1.0,
                            "timeline_start": 0.0,
                            "timeline_end": 1.0,
                            "sequence_order": 0,
                            "properties": {},
                        }
                    ],
                }
            ],
        },
        total_duration=1.0,
        version_number=1,
    )
    db_session.add(tl)
    await db_session.commit()
    await db_session.refresh(tl)

    svc = PreviewService()
    job = await svc.create_preview_job(test_project.id, tl.id, test_project.user_id)
    assert job.success and job.render_job
    result = await svc.execute_preview_render(job.render_job.id)
    assert result.success, result.error
    assert result.output_path and Path(result.output_path).stat().st_size > 0
    assert (result.render_job.width, result.render_job.height) == (360, 640)

    probe = subprocess.run(
        [
            FFPROBE, "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "json",
            result.output_path,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    stream = json.loads(probe.stdout)["streams"][0]
    assert (stream["width"], stream["height"]) == (360, 640)
