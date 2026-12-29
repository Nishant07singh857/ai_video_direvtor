"""P2 proof tests: route auth/ownership, path traversal defense, FFT multicam sync, snapshot undo, compiler color grading, and single-source presets."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import get_password_hash
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.models.phase4 import Timeline
from app.models.project import Project
from app.models.rendering import RenderCache, RenderJob, RenderJobStatus, RenderJobType
from app.models.user import User
from app.services import storage as storage_mod
from app.services.batch_export_service import get_ffmpeg_args_for_preset as batch_args_getter
from app.services.export_presets_service import get_ffmpeg_args_for_preset
from app.services.render_presets import EXPORT_PRESETS, build_export_ffmpeg_cmd
from app.services.storage import LocalStorageService
from video_engine.rendering.ffmpeg_renderer import render_timeline
from video_engine.rendering.timeline_to_ffmpeg import ResolvedClip, TimelineCompiler


FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


async def _register_second_user(client: AsyncClient, db_session: AsyncSession, suffix: str) -> tuple[User, dict]:
    email = f"other-{suffix}@example.com"
    user = User(
        email=email,
        full_name=f"Other {suffix}",
        hashed_password=get_password_hash("StrongPass!123"),
        is_active=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    login = await client.post("/api/v1/auth/login", data={"username": email, "password": "StrongPass!123"})
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    return user, {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_p2_all_hardened_routes_require_auth_and_dead_routes_removed(
    client: AsyncClient, test_project: Project, test_timeline: Timeline, test_media: MediaAsset
):
    # Removed fake skeleton routers must return 404
    assert (await client.post("/api/v1/link-extractor/extract", json={"url": "https://youtu.be/abc"})).status_code == 404
    assert (await client.get("/api/v1/project-management/")).status_code == 404

    # Previously unauthenticated routes must return 401 without credentials
    endpoints = [
        ("GET", "/api/v1/audio-engine/config", None),
        ("POST", "/api/v1/audio-engine/auto-duck", {"timeline_id": str(test_timeline.id)}),
        ("GET", f"/api/v1/audio-engine/waveform/{test_media.id}", None),
        ("POST", "/api/v1/graphics/add-text", {"timeline_id": str(test_timeline.id), "text": "x"}),
        ("GET", f"/api/v1/graphics/{test_timeline.id}", None),
        ("GET", "/api/v1/compositing/", None),
        ("POST", "/api/v1/compositing/blend-mode", {"clip_id": "c1", "blend_mode": "normal"}),
        ("GET", "/api/v1/compositing/c1", None),
        ("GET", "/api/v1/effects/presets", None),
        ("POST", "/api/v1/effects/apply", {"clip_id": "c1", "effect_type": "blur"}),
        ("GET", "/api/v1/effects/clip/c1", None),
        ("GET", f"/api/v1/effects/preview-frame/c1", None),
        ("GET", "/api/v1/multicam/", None),
        ("GET", f"/api/v1/multicam/sequences/{test_project.id}", None),
        ("POST", "/api/v1/search/shots", {"query": "test"}),
        ("POST", "/api/v1/search/transcript", {"query": "test"}),
        ("POST", f"/api/v1/timelines/{test_timeline.id}/clips", {"media_id": str(test_media.id)}),
        ("PATCH", f"/api/v1/timelines/{test_timeline.id}/clips/c1", {"volume": 0.5}),
        ("GET", f"/api/v1/rendering/jobs/{uuid4()}/progress-stream", None),
        ("GET", "/api/v1/image-editing/", None),
        ("GET", "/api/v1/interchange/", None),
        ("GET", "/api/v1/media-management/", None),
        ("GET", "/api/v1/social-ai/platforms", None),
        ("GET", "/api/v1/templates", None),
    ]
    for method, url, payload in endpoints:
        resp = await client.request(method, url, json=payload) if payload is not None else await client.request(method, url)
        assert resp.status_code == 401, f"{method} {url} unexpectedly returned {resp.status_code}"


@pytest.mark.asyncio
async def test_p2_cross_user_isolation_and_path_traversal_blocked(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
    test_project: Project,
    test_timeline: Timeline,
    test_media: MediaAsset,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    isolated = LocalStorageService(str(tmp_path / "media"))
    monkeypatch.setattr(storage_mod, "_local_storage", isolated)
    monkeypatch.setattr(settings, "MEDIA_STORAGE_ROOT", str(tmp_path / "media"))

    # Put a secret file outside MEDIA_STORAGE_ROOT
    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("TOP_SECRET", encoding="utf-8")

    # Path traversal and arbitrary file_path must fail with 400/403
    for payload in [{"file_path": str(outside_secret)}, {"file_path": "../outside_secret.txt"}]:
        r_stats = await client.post("/api/v1/audio-mixer/stats", json=payload, headers=auth_headers)
        assert r_stats.status_code in (400, 403), r_stats.text
        r_thumb = await client.post(
            "/api/v1/thumbnail/add-text-overlay",
            json={"image_path": str(outside_secret), "title": "Hack"},
            headers=auth_headers,
        )
        assert r_thumb.status_code in (400, 403), r_thumb.text

    # Second user cannot access/mutate test_user's smart-cut, compositing, graphics, multicam, or render progress SSE
    _, other_hdrs = await _register_second_user(client, db_session, "p2iso")
    r_sc = await client.post("/api/v1/smart-cut/silence", json={"media_id": str(test_media.id)}, headers=other_hdrs)
    assert r_sc.status_code == 404
    r_gr = await client.get(f"/api/v1/graphics/{test_timeline.id}", headers=other_hdrs)
    assert r_gr.status_code == 404
    r_mc = await client.get(f"/api/v1/multicam/sequences/{test_project.id}", headers=other_hdrs)
    assert r_mc.status_code == 404
    r_wf = await client.get(f"/api/v1/audio-engine/waveform/{test_media.id}", headers=other_hdrs)
    assert r_wf.status_code == 404

    job = RenderJob(
        project_id=test_project.id,
        timeline_id=test_timeline.id,
        job_type=RenderJobType.PREVIEW,
        status=RenderJobStatus.QUEUED,
        progress=0,
    )
    db_session.add(job)
    await db_session.commit()
    await db_session.refresh(job)
    r_sse = await client.get(f"/api/v1/rendering/jobs/{job.id}/progress-stream", headers=other_hdrs)
    assert r_sse.status_code == 404


@pytest.mark.asyncio
async def test_p2_real_snapshot_undo_restores_timeline_and_invalidates_cache(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_project: Project, test_timeline: Timeline
):
    original_json = {
        "version": 1,
        "total_duration": 6.0,
        "tracks": [
            {
                "id": "v1",
                "type": "video",
                "clips": [
                    {
                        "id": "clip-undo-1",
                        "type": "video",
                        "timeline_start": 0.0,
                        "timeline_end": 6.0,
                        "timeline_duration": 6.0,
                        "source_start": 0.0,
                        "source_end": 6.0,
                        "source_duration": 6.0,
                        "source": {"storage_key": "dummy.mp4"},
                    }
                ],
            }
        ],
    }
    test_timeline.timeline_json = original_json
    test_timeline.total_duration = 6.0
    await db_session.commit()

    cache_row = RenderCache(
        project_id=test_project.id,
        timeline_id=test_timeline.id,
        cache_key="hash-before-undo",
        storage_key="renders/cache.mp4",
        is_valid=True,
    )
    db_session.add(cache_row)
    await db_session.commit()

    # Apply a TRIM edit shortening clip from 6s to 3s
    edit_resp = await client.post(
        f"/api/v1/projects/{test_project.id}/timelines/{test_timeline.id}/edits",
        json={
            "operation_type": "trim",
            "target_item_id": "clip-undo-1",
            "parameters": {"trim_end": 3.0},
        },
        headers=auth_headers,
    )
    assert edit_resp.status_code == 200, edit_resp.text
    assert edit_resp.json()["timeline"]["total_duration"] == pytest.approx(3.0)

    # Re-validate cache to prove undo also invalidates cache
    cache_row.is_valid = True
    await db_session.commit()

    undo_resp = await client.post(
        f"/api/v1/projects/{test_project.id}/timelines/{test_timeline.id}/undo",
        headers=auth_headers,
    )
    assert undo_resp.status_code == 200, undo_resp.text
    assert undo_resp.json()["timeline"]["total_duration"] == pytest.approx(6.0)
    await db_session.refresh(cache_row)
    assert cache_row.is_valid is False


@pytest.mark.asyncio
@pytest.mark.skipif(not FFMPEG, reason="ffmpeg is required")
async def test_p2_multicam_real_fft_audio_sync_and_color_wheels_render(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
    test_project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    isolated = LocalStorageService(str(tmp_path / "media"))
    monkeypatch.setattr(storage_mod, "_local_storage", isolated)
    monkeypatch.setattr(settings, "MEDIA_STORAGE_ROOT", str(tmp_path / "media"))

    # Create two clips with a sharp clapper/tone impulse at t=1.0s (Cam A) and t=2.5s (Cam B)
    # Using a distinct broadband chirp between t=[1.0,1.2] vs [2.5,2.7] so cross-correlation lag is ~ +1.5s
    cam_a_key = f"projects/{test_project.id}/cam_a.mp4"
    cam_b_key = f"projects/{test_project.id}/cam_b.mp4"
    cam_a_path = Path(isolated.get_path(cam_a_key))
    cam_b_path = Path(isolated.get_path(cam_b_key))
    cam_a_path.parent.mkdir(parents=True, exist_ok=True)

    for out_p, delay_ms in [(cam_a_path, 1000), (cam_b_path, 2500)]:
        subprocess.run(
            [
                FFMPEG, "-y",
                "-f", "lavfi", "-i", "color=c=0x808080:s=160x90:r=12:d=5",
                "-f", "lavfi", "-i", "sine=frequency=650:sample_rate=16000:duration=0.25",
                "-filter_complex", f"[1:a]adelay={delay_ms}|{delay_ms},apad=whole_dur=5[aout]",
                "-map", "0:v", "-map", "[aout]",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                str(out_p),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    asset_a = MediaAsset(
        project_id=test_project.id, original_filename="cam_a.mp4", storage_key=cam_a_key,
        media_type=MediaType.VIDEO, mime_type="video/mp4", file_size=cam_a_path.stat().st_size,
        checksum="cama", status=MediaStatus.READY, duration=5.0, width=160, height=90, fps=12.0,
    )
    asset_b = MediaAsset(
        project_id=test_project.id, original_filename="cam_b.mp4", storage_key=cam_b_key,
        media_type=MediaType.VIDEO, mime_type="video/mp4", file_size=cam_b_path.stat().st_size,
        checksum="camb", status=MediaStatus.READY, duration=5.0, width=160, height=90, fps=12.0,
    )
    db_session.add_all([asset_a, asset_b])
    await db_session.commit()
    await db_session.refresh(asset_a)
    await db_session.refresh(asset_b)

    mc_resp = await client.post(
        "/api/v1/multicam/sequences",
        json={
            "project_id": str(test_project.id),
            "name": "Sync Clap Test",
            "sync_method": "audio_sync",
            "angles": [
                {"media_id": str(asset_a.id), "label": "Cam A"},
                {"media_id": str(asset_b.id), "label": "Cam B"},
            ],
        },
        headers=auth_headers,
    )
    assert mc_resp.status_code == 200, mc_resp.text
    angles = mc_resp.json()["angles"]
    assert abs(angles[0]["offset_seconds"] - 0.0) < 0.05
    # Cam B burst is 1.5s later -> real FFT lag must be near +1.5s (fake formula (5*0.15)%3 = 0.75s)
    assert 1.35 <= angles[1]["offset_seconds"] <= 1.65, f"Unexpected FFT offset: {angles[1]}"

    # Render same gray frame without vs with green color_wheels shift and inspect real pixel delta
    compiler = TimelineCompiler()
    resolved = [
        ResolvedClip(
            clip_id="c1",
            track_type="video",
            source_path=str(cam_a_path),
            source_start=0.0,
            source_end=1.0,
            source_duration=1.0,
            timeline_start=0.0,
            timeline_end=1.0,
            timeline_duration=1.0,
            sequence_order=0,
        )
    ]

    base_tl = {"version": 1, "total_duration": 1.0, "tracks": []}
    graded_tl = {
        **base_tl,
        "color_grading": {
            "exposure": 0.0,
            "contrast": 0,
            "color_wheels": {
                "lift": {"r": 0.0, "g": 0.4, "b": -0.3},
                "gamma": {"r": -0.2, "g": 0.5, "b": -0.2},
                "gain": {"r": 0.0, "g": 0.3, "b": -0.3},
            },
        },
    }

    out_base = tmp_path / "base.mp4"
    out_graded = tmp_path / "graded.mp4"
    comp_base = compiler.compile(base_tl, resolved, {"width": 160, "height": 90, "fps": 12, "preset": "ultrafast"})
    comp_graded = compiler.compile(graded_tl, resolved, {"width": 160, "height": 90, "fps": 12, "preset": "ultrafast"})

    res1 = await render_timeline(
        inputs=comp_base.ffmpeg_inputs.inputs,
        input_options=comp_base.ffmpeg_inputs.input_options,
        filter_complex=comp_base.ffmpeg_inputs.filter_complex,
        output_mapping=comp_base.ffmpeg_inputs.output_mapping,
        output_options=comp_base.ffmpeg_inputs.output_options,
        output_path=str(out_base),
        total_duration=comp_base.total_duration,
        ffmpeg_path=FFMPEG,
        ffprobe_path=FFPROBE or "ffprobe",
    )
    res2 = await render_timeline(
        inputs=comp_graded.ffmpeg_inputs.inputs,
        input_options=comp_graded.ffmpeg_inputs.input_options,
        filter_complex=comp_graded.ffmpeg_inputs.filter_complex,
        output_mapping=comp_graded.ffmpeg_inputs.output_mapping,
        output_options=comp_graded.ffmpeg_inputs.output_options,
        output_path=str(out_graded),
        total_duration=comp_graded.total_duration,
        ffmpeg_path=FFMPEG,
        ffprobe_path=FFPROBE or "ffprobe",
    )
    assert res1.success and res2.success, f"res1={res1.error_message}, res2={res2.error_message}"

    # Extract 1st frame PNG from both and confirm green channel increased relative to blue/red
    frame1 = tmp_path / "f1.png"
    frame2 = tmp_path / "f2.png"
    for vid, img_out in [(out_base, frame1), (out_graded, frame2)]:
        subprocess.run([FFMPEG, "-y", "-i", str(vid), "-vframes", "1", str(img_out)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    arr1 = np.array(Image.open(frame1), dtype=np.float32)
    arr2 = np.array(Image.open(frame2), dtype=np.float32)
    assert float(arr2[:, :, 1].mean()) > float(arr1[:, :, 1].mean()) + 15.0
    assert float(arr2[:, :, 2].mean()) < float(arr1[:, :, 2].mean()) - 10.0


def test_p2_single_source_presets_and_ffmpeg_filter_escaping():
    assert get_ffmpeg_args_for_preset("youtube_1080p") == batch_args_getter("youtube_1080p")
    assert f"scale={EXPORT_PRESETS['youtube_1080p']['width']}:{EXPORT_PRESETS['youtube_1080p']['height']}" in " ".join(get_ffmpeg_args_for_preset("youtube_1080p"))
    cmd = build_export_ffmpeg_cmd(
        "in.mp4",
        "out.mp4",
        "youtube_1080p",
        watermark_text="Brand: 100% 'Live'",
        burn_subtitles_path=r"C:\subs\test:file's.srt",
    )
    vf_arg = cmd[cmd.index("-vf") + 1]
    assert "\\:" in vf_arg
    assert "\\'" in vf_arg or "\\\\\\'" in vf_arg
