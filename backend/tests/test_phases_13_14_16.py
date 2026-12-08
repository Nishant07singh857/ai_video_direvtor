import shutil
import subprocess
import uuid
from pathlib import Path
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.config import settings
from app.models import Timeline, Project
from app.models.compositing import ClipCompositing, BlendMode
from app.models.graphics import GraphicsLayer, GraphicsLayerType
from app.models.effects import Effect, EffectType
from app.api.effects import effects_to_ffmpeg_filters
from app.services import storage as storage_mod
from app.services.storage import LocalStorageService
from app.services.compositing_service import (
    apply_blend_mode,
    set_clip_opacity,
    apply_picture_in_picture,
    get_clip_compositing,
)
from video_engine.rendering.timeline_to_ffmpeg import TimelineCompiler, build_multitrack_overlay, ResolvedClip


@pytest.fixture
async def sample_project_and_timeline(
    db_session: AsyncSession, test_user, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    isolated_storage = LocalStorageService(str(tmp_path / "media"))
    monkeypatch.setattr(storage_mod, "_local_storage", isolated_storage)
    monkeypatch.setattr(settings, "MEDIA_STORAGE_ROOT", str(tmp_path / "media"))

    project = Project(
        name="Test Project Phases 13 14 16",
        user_id=test_user.id,
    )
    db_session.add(project)
    await db_session.commit()
    await db_session.refresh(project)

    storage_key = f"projects/{project.id}/alpha.mp4"
    alpha_path = Path(isolated_storage.get_path(storage_key))
    alpha_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        subprocess.run(
            [
                ffmpeg_bin, "-y",
                "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=12:d=6",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                str(alpha_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    timeline = Timeline(
        project_id=project.id,
        version_number=1,
        total_duration=10.0,
        timeline_json={
            "tracks": [
                {
                    "id": "track-video-1",
                    "type": "video",
                    "clips": [
                        {
                            "id": "clip-alpha",
                            "start": 0.0,
                            "duration": 5.0,
                            "source": {"storage_key": storage_key},
                            "properties": {},
                        },
                        {
                            "id": "clip-beta",
                            "start": 5.0,
                            "duration": 5.0,
                            "properties": {},
                        },
                    ],
                }
            ],
            "graphics_layers": [],
        },
    )
    db_session.add(timeline)
    await db_session.commit()
    await db_session.refresh(timeline)
    return project, timeline


# ===========================================================================
# Phase 13 Compositing Tests
# ===========================================================================

@pytest.mark.asyncio
async def test_compositing_service_blend_modes(db_session: AsyncSession, sample_project_and_timeline):
    _, timeline = sample_project_and_timeline
    modes = ["normal", "multiply", "screen", "overlay", "darken", "lighten", "soft_light", "hard_light"]

    for mode in modes:
        comp = await apply_blend_mode(
            clip_id="clip-alpha",
            blend_mode=mode,
            opacity=0.85,
            db=db_session,
        )
        assert comp.blend_mode.value == mode
        assert comp.opacity == 0.85

    # Check set_clip_opacity
    comp = await set_clip_opacity("clip-alpha", 0.5, db=db_session)
    assert comp.opacity == 0.5


@pytest.mark.asyncio
async def test_compositing_service_picture_in_picture(db_session: AsyncSession, sample_project_and_timeline):
    _, timeline = sample_project_and_timeline
    pip_res = await apply_picture_in_picture(
        timeline_id=timeline.id,
        main_clip_id="clip-alpha",
        overlay_clip_id="clip-beta",
        position="top-right",
        size=0.25,
        db=db_session,
    )
    assert pip_res["status"] == "success"
    assert pip_res["position_x"] == 0.35
    assert pip_res["position_y"] == -0.35
    assert pip_res["scale_x"] == 0.25
    assert pip_res["scale_y"] == 0.25

    # Verify query
    comp_data = await get_clip_compositing("clip-beta", db=db_session)
    assert comp_data["position_x"] == 0.35
    assert comp_data["scale_x"] == 0.25


@pytest.mark.asyncio
async def test_compositing_api_endpoints(client: AsyncClient, auth_headers: dict, sample_project_and_timeline):
    _, timeline = sample_project_and_timeline

    # 1. POST /api/v1/compositing/blend-mode
    resp = await client.post(
        "/api/v1/compositing/blend-mode",
        json={"clip_id": "clip-alpha", "blend_mode": "overlay", "opacity": 0.75},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["blend_mode"] == "overlay"
    assert data["opacity"] == 0.75

    # 2. POST /api/v1/compositing/picture-in-picture
    resp = await client.post(
        "/api/v1/compositing/picture-in-picture",
        json={
            "timeline_id": str(timeline.id),
            "main_clip_id": "clip-alpha",
            "overlay_clip_id": "clip-beta",
            "position": "bottom-right",
            "size": 0.3,
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["position_x"] == 0.35
    assert data["position_y"] == 0.35
    assert data["scale_x"] == 0.3

    # 3. GET /api/v1/compositing/{clip_id}
    resp = await client.get("/api/v1/compositing/clip-alpha", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["blend_mode"] == "overlay"

    # 4. POST /api/v1/compositing/chroma-key
    resp = await client.post(
        "/api/v1/compositing/chroma-key",
        json={
            "clip_id": "clip-alpha",
            "color": "#00FF00",
            "similarity": 0.35,
            "blend": 0.15,
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200
    ck_data = resp.json()
    assert ck_data["chroma_key"]["color"] == "#00FF00"
    assert ck_data["compositing"]["chroma_key_color"] == "#00FF00"

    # 5. GET /api/v1/compositing/preview-frame/{timeline_id}
    resp = await client.get(
        f"/api/v1/compositing/preview-frame/{timeline.id}?time_seconds=1.5",
        headers=auth_headers,
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/jpeg"
    assert len(resp.content) > 100

    # Clip without playable media must 404 (no fake black frame)
    no_media_resp = await client.get(
        f"/api/v1/compositing/preview-frame/{timeline.id}?time_seconds=6.5",
        headers=auth_headers,
    )
    assert no_media_resp.status_code == 404



# ===========================================================================
# Phase 14 Motion Graphics Tests
# ===========================================================================

@pytest.mark.asyncio
async def test_graphics_api_add_text_and_crud(
    client: AsyncClient, auth_headers: dict, sample_project_and_timeline, db_session: AsyncSession
):
    _, timeline = sample_project_and_timeline

    # 1. Add single text layer
    resp = await client.post(
        "/api/v1/graphics/add-text",
        json={
            "timeline_id": str(timeline.id),
            "text": "Welcome to AI Video Director",
            "start_time": 1.0,
            "duration": 4.0,
            "font_size": 52,
            "font_color": "#00FFAA",
            "position_x": 0.5,
            "position_y": 0.2,
            "font_family": "Arial",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200
    layer = resp.json()["layer"]
    layer_id = layer["id"]
    assert layer["content"] == "Welcome to AI Video Director"
    assert layer["font_size"] == 52

    # 2. Add lower-third (stacked text layers)
    resp_lt = await client.post(
        "/api/v1/graphics/add-lower-third",
        json={
            "timeline_id": str(timeline.id),
            "name": "Jane Director",
            "title": "Lead Cinematographer",
            "start_time": 2.0,
            "duration": 5.0,
        },
        headers=auth_headers,
    )
    assert resp_lt.status_code == 200
    layers = resp_lt.json()["layers"]
    assert len(layers) == 2
    assert layers[0]["content"] == "Jane Director"
    assert layers[1]["content"] == "Lead Cinematographer"

    # 3. List layers
    list_resp = await client.get(f"/api/v1/graphics/{timeline.id}", headers=auth_headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 3

    # 4. Update layer
    update_resp = await client.put(
        f"/api/v1/graphics/{layer_id}",
        json={"text": "Updated Title Header", "font_size": 64},
        headers=auth_headers,
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["layer"]["content"] == "Updated Title Header"
    assert update_resp.json()["layer"]["font_size"] == 64

    # 5. Delete layer
    del_resp = await client.delete(f"/api/v1/graphics/{layer_id}", headers=auth_headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted_id"] == layer_id

    # Verify list total decreased
    list_resp2 = await client.get(f"/api/v1/graphics/{timeline.id}", headers=auth_headers)
    assert list_resp2.json()["total"] == 2


# ===========================================================================
# Phase 16 Effects System Tests
# ===========================================================================

def test_ffmpeg_effect_filters_mapping():
    compiler = TimelineCompiler()

    # Test blur mapping
    filters = compiler._build_clip_effects({"effects": [{"type": "blur", "intensity": 6}]})
    assert len(filters) == 1
    assert "boxblur=luma_radius=6:luma_power=1" in filters[0]

    # Test sharpen mapping
    filters = compiler._build_clip_effects({"effects": [{"type": "sharpen", "intensity": 2.2}]})
    assert len(filters) == 1
    assert "unsharp=luma_msize_x=5:luma_msize_y=5:luma_amount=2.2" in filters[0]

    # Test vignette mapping
    filters = compiler._build_clip_effects({"effects": [{"type": "vignette", "intensity": 0.7}]})
    assert len(filters) == 1
    assert "vignette=PI/4*0.7" in filters[0]

    # Test film grain mapping
    filters = compiler._build_clip_effects({"effects": [{"type": "film_grain", "intensity": 35}]})
    assert len(filters) == 1
    assert "noise=alls=35:allf=t+u" in filters[0]

    # Test multi-effect stacking
    filters = compiler._build_clip_effects({
        "effects": [
            {"type": "blur", "intensity": 3},
            {"type": "vignette", "intensity": 0.5},
            {"type": "film_grain", "intensity": 20},
        ]
    })
    assert len(filters) == 3


@pytest.mark.asyncio
async def test_effects_api_presets_and_crud(client: AsyncClient, auth_headers: dict, sample_project_and_timeline):
    _, timeline = sample_project_and_timeline

    # 1. GET /api/v1/effects/presets
    preset_resp = await client.get("/api/v1/effects/presets", headers=auth_headers)
    assert preset_resp.status_code == 200
    presets = preset_resp.json()["presets"]
    assert len(presets) >= 6

    # 2. POST /api/v1/effects/apply
    apply_resp = await client.post(
        "/api/v1/effects/apply",
        json={
            "clip_id": "clip-alpha",
            "effect_type": "blur",
            "intensity": 5.0,
            "timeline_id": str(timeline.id),
        },
        headers=auth_headers,
    )
    assert apply_resp.status_code == 200
    eff = apply_resp.json()["effect"]
    effect_id = eff["id"]
    assert eff["effect_type"] == "blur"
    assert eff["intensity"] == 5.0

    # Apply second effect (vignette)
    await client.post(
        "/api/v1/effects/apply",
        json={
            "clip_id": "clip-alpha",
            "effect_type": "vignette",
            "intensity": 0.65,
            "timeline_id": str(timeline.id),
        },
        headers=auth_headers,
    )

    # 3. GET /api/v1/effects/clip/{clip_id}
    list_resp = await client.get("/api/v1/effects/clip/clip-alpha", headers=auth_headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 2

    # 4. DELETE /api/v1/effects/{effect_id}
    del_resp = await client.delete(f"/api/v1/effects/{effect_id}", headers=auth_headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted_id"] == effect_id

    # Verify only 1 effect left
    list_resp2 = await client.get("/api/v1/effects/clip/clip-alpha", headers=auth_headers)
    assert list_resp2.json()["total"] == 1


def test_effects_to_ffmpeg_filters_enabled_and_disabled():
    effects = [
        {"type": "blur", "intensity": 0.5, "enabled": True},
        {"type": "sharpen", "intensity": 0.8, "enabled": False},
        {"type": "brightness", "intensity": 0.7, "enabled": True},
        {"type": "contrast", "intensity": 0.6, "enabled": False},
        {"type": "vignette", "intensity": 0.4, "enabled": True},
    ]
    filters_str = effects_to_ffmpeg_filters(effects)
    # sharpen and contrast should be excluded because enabled=False
    assert "boxblur=luma_radius=5:luma_power=1" in filters_str
    assert "unsharp" not in filters_str
    assert "eq=brightness=0.19999999999999996" in filters_str or "eq=brightness=0.2" in filters_str
    assert "contrast" not in filters_str
    assert "vignette=PI/4*0.4" in filters_str


@pytest.mark.asyncio
async def test_effects_toggle_and_preview(client: AsyncClient, auth_headers: dict, sample_project_and_timeline):
    _, timeline = sample_project_and_timeline

    # Apply effect
    apply_resp = await client.post(
        "/api/v1/effects/apply",
        json={
            "clip_id": "clip-alpha",
            "effect_type": "blur",
            "intensity": 4.0,
            "timeline_id": str(timeline.id),
        },
        headers=auth_headers,
    )
    assert apply_resp.status_code == 200
    effect_id = apply_resp.json()["effect"]["id"]
    assert apply_resp.json()["effect"]["enabled"] is True

    # Toggle off
    toggle_resp = await client.patch(f"/api/v1/effects/{effect_id}/toggle", headers=auth_headers)
    assert toggle_resp.status_code == 200
    assert toggle_resp.json()["enabled"] is False
    assert toggle_resp.json()["effect"]["enabled"] is False

    # Check clip effects list reflects enabled=False
    clip_resp = await client.get("/api/v1/effects/clip/clip-alpha", headers=auth_headers)
    assert clip_resp.status_code == 200
    eff_item = next(e for e in clip_resp.json()["effects"] if e["id"] == effect_id)
    assert eff_item["enabled"] is False

    # Toggle back on
    toggle_resp2 = await client.patch(f"/api/v1/effects/{effect_id}/toggle", headers=auth_headers)
    assert toggle_resp2.status_code == 200
    assert toggle_resp2.json()["enabled"] is True
    assert toggle_resp2.json()["effect"]["enabled"] is True

    # Test real media preview frame endpoint
    preview_resp = await client.get(
        "/api/v1/effects/preview-frame/clip-alpha?time_seconds=1.0",
        headers=auth_headers,
    )
    assert preview_resp.status_code == 200
    assert preview_resp.headers["content-type"] == "image/jpeg"
    assert len(preview_resp.content) > 100

    # Clip without media must return 404 (no fake black frame)
    no_media_resp = await client.get(
        "/api/v1/effects/preview-frame/clip-beta?time_seconds=0.5",
        headers=auth_headers,
    )
    assert no_media_resp.status_code == 404


# ===========================================================================
# Phase 13 Multi-Layer V1/V2/V3 Track Overlay Tests
# ===========================================================================

def test_multitrack_overlay_filter_chain():
    # 1. Standard V1/V2/V3 overlay
    tracks = {
        "V1": [{"label": "V1_output"}],
        "V2": [{"label": "V2_clip", "start": 0.0, "end": 5.0}],
        "V3": [{"label": "V3_clip", "start": 1.0, "end": 4.0, "pos_x": 100, "pos_y": 50}],
    }
    result = build_multitrack_overlay(tracks)
    assert "[V1_output][V2_clip]overlay=x=0:y=0:enable='between(t,0,5)'[v12]" in result
    assert "[v12][V3_clip]overlay=x=100:y=50:enable='between(t,1,4)'[v123]" in result

    # 2. Overlay with opacity < 1.0
    tracks_with_opacity = {
        "V1": [{"label": "V1_output"}],
        "V2": [{"label": "V2_clip", "start": 0.0, "end": 5.0, "opacity": 0.75}],
        "V3": [{"label": "V3_clip", "start": 0.0, "end": 5.0, "opacity": 1.0}],
    }
    result_opacity = build_multitrack_overlay(tracks_with_opacity)
    # Opacity filter check: format=yuva420p,colorchannelmixer=aa=0.75
    assert "[V2_clip]format=yuva420p,colorchannelmixer=aa=0.75[V2_clip_alpha]" in result_opacity
    assert "[V1_output][V2_clip_alpha]overlay=x=0:y=0:enable='between(t,0,5)'[v12]" in result_opacity
    assert "[v12][V3_clip]overlay=x=0:y=0:enable='between(t,0,5)'[v123]" in result_opacity

    # 3. Compiler method delegation
    compiler = TimelineCompiler()
    res_compiler = compiler.build_multitrack_overlay(tracks)
    assert res_compiler == result


def test_multitrack_overlay_integer_keys_and_resolved_clips():
    compiler = TimelineCompiler()
    tracks = {
        0: [ResolvedClip("c0", "video", "test0.mp4", 0, 5, 5, 0, 5, 5, 0, track_index=0)],
        1: [ResolvedClip("c1", "video", "test1.mp4", 0, 3, 3, 1, 4, 3, 0, properties={"opacity": 0.5, "pos_x": 64, "pos_y": 32}, track_index=1)],
        2: [ResolvedClip("c2", "video", "test2.mp4", 0, 2, 2, 2, 4, 2, 0, properties={"opacity": 1.0, "position_x": 128, "position_y": 96}, track_index=2)],
    }
    result = compiler.build_multitrack_overlay(tracks)
    # Track 0 -> V1, Track 1 -> V2, Track 2 -> V3
    assert "format=yuva420p,colorchannelmixer=aa=0.5" in result
    assert "overlay=x=64:y=32:enable='between(t,1,4)'[v12]" in result
    assert "overlay=x=128:y=96:enable='between(t,2,4)'[v123]" in result
