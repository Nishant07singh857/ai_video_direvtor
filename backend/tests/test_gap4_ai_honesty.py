"""Gap 4 AI-honesty tests: no fake captions/scores/labels/timelines/clips.

Each test asserts behaviour that FAILS on d472315 (fake caption success,
synthetic training labels, empty style timeline, invented swarm intro clip,
empty-string transcript, dead dataset helper, RLHF mislabelling).

FEATURE INVENTORY (Team C area)
WORKING/FIXED:
- Captions: attach real timed TranscriptSegment rows / stored segments;
  501 transcription_unavailable otherwise (no transcription claim).
- Lumetri preset suggestion: deterministic rules on real vision shots,
  labelled rule-based (not AI); visible error without analysis.
- Critic score (api.ts): missing score = null/no grade, never invented.
- Model training: labelled rows only, unlabelled excluded+counted,
  <5 labelled = 400 with counts; predict uses trained artifact.
- Correction log (legacy /rlhf route): honest naming, status endpoint,
  no retraining claim; aliases kept for backward compatibility.
- Dataset builder: consent enforced in service, anonymised records,
  real director-decision extraction.
- Styles clone: timeline/slots from probed duration + detected cuts;
  422 when unprobeable. Template engine: rule-based slot scoring,
  missing slot duration = error (no fixed 3.0s invention).
- Swarm: LLM/CV clip selection validated; empty = visible failed state,
  never an invented intro clip; LLM transcript discarded (metadata only).
- AI provider: LLM text (configured only), Pillow vision stats,
  ffprobe audio metadata with transcript=None/unavailable.
- Prompt directives: rule-based parser labelled as such; smart crop and
  blurry removal require real CV analysis (501 otherwise) and blurry
  removal really removes matching clips.
REMOVED: synthetic training labels, mock Lumetri payload, ??85 score,
fake caption success, fixed style slots/empty timeline, swarm intro
fallback, empty-string transcripts, dead extract_timeline_decisions stub.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _timeline(project_id, timeline_json=None):
    from app.models.phase4 import Timeline, TimelineStatus

    return Timeline(
        id=uuid.uuid4(),
        project_id=project_id,
        version_number=1,
        timeline_json=timeline_json
        or {
            "schema": "ai-video-director-timeline-v1",
            "tracks": [
                {
                    "id": "v1",
                    "type": "video",
                    "clips": [
                        {
                            "id": "c1",
                            "source": {"storage_key": "a.mp4"},
                            "source_start": 0,
                            "source_end": 4,
                            "timeline_start": 0,
                            "timeline_duration": 4,
                        }
                    ],
                }
            ],
            "total_duration": 4.0,
        },
        total_duration=4.0,
        status=TimelineStatus.DRAFT,
    )


# ---------------------------------------------------------------- captions


@pytest.mark.asyncio
async def test_gap4_captions_unavailable_without_transcript_segments(
    client, db_session, auth_headers, test_project
):
    tl = _timeline(test_project.id)
    db_session.add(tl)
    await db_session.commit()

    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/ai-director/prompt",
        json={"prompt": "Generate captions", "timeline_id": str(tl.id)},
        headers=auth_headers,
    )
    assert resp.status_code == 501, resp.text
    assert "transcription_unavailable" in resp.json()["detail"]
    # No fake success was persisted.
    await db_session.refresh(tl)
    assert not (tl.timeline_json.get("subtitles") or {}).get("segments")


@pytest.mark.asyncio
async def test_gap4_captions_attach_real_timed_transcript_segments(
    client, db_session, auth_headers, test_project, test_media
):
    from app.models.analysis import TranscriptSegment

    db_session.add_all(
        [
            TranscriptSegment(
                id=uuid.uuid4(), media_asset_id=test_media.id,
                start_time=0.5, end_time=2.0, text="Hello world",
            ),
            TranscriptSegment(
                id=uuid.uuid4(), media_asset_id=test_media.id,
                start_time=2.0, end_time=3.5, text="Second line",
            ),
        ]
    )
    tl = _timeline(test_project.id)
    db_session.add(tl)
    await db_session.commit()

    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/ai-director/prompt",
        json={"prompt": "Add viral captions", "timeline_id": str(tl.id)},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    subtitles = resp.json()["timeline_json"]["subtitles"]
    assert subtitles["segment_count"] == 2
    assert subtitles["segments"][0] == {
        "start": 0.5, "end": 2.0, "text": "Hello world",
        "media_asset_id": str(test_media.id),
    }
    assert "no new transcription" in resp.json()["message"]


# ---------------------------------------------------------------- training


@pytest.mark.asyncio
async def test_gap4_training_unlabelled_rows_excluded_and_400(
    client, auth_headers, tmp_path, monkeypatch
):
    from app.api import model_training as mt_api

    ds_dir = tmp_path / "ds"
    ds_dir.mkdir()
    unlabelled = [
        {"clip_count": 8 + i, "avg_shot_duration": 2.0, "motion_score": 0.7}
        for i in range(8)
    ]
    (ds_dir / "unlabelled.jsonl").write_text(
        "\n".join(json.dumps(r) for r in unlabelled), encoding="utf-8"
    )
    monkeypatch.setattr(mt_api.trainer, "dataset_path", ds_dir)

    resp = await client.post(
        "/api/v1/model-training/run_pipeline",
        json={"model_type": "RANKING", "dataset_filename": "unlabelled.jsonl"},
        headers=auth_headers,
    )
    assert resp.status_code == 400, resp.text
    detail = resp.json()["detail"]
    assert "insufficient real training data" in detail
    assert "0 labelled" in detail
    assert "unlabelled" in detail and "excluded" in detail


@pytest.mark.asyncio
async def test_gap4_training_counts_excluded_unlabelled_beside_real_labels(
    client, auth_headers, tmp_path, monkeypatch
):
    from app.api import model_training as mt_api
    from app.core.config import settings

    monkeypatch.setattr(settings, "MEDIA_STORAGE_ROOT", str(tmp_path / "media"))
    ds_dir = tmp_path / "ds2"
    ds_dir.mkdir()
    labelled = [
        {"clip_count": 8, "avg_shot_duration": 2.0, "motion_score": 0.7,
         "audio_energy": 0.65, "pacing_variance": 0.2, "error_penalty": 0.05,
         "target_score": 0.88},
        {"clip_count": 12, "avg_shot_duration": 1.6, "motion_score": 0.8,
         "audio_energy": 0.72, "pacing_variance": 0.18, "error_penalty": 0.04,
         "target_score": 0.91},
        {"clip_count": 4, "avg_shot_duration": 5.0, "motion_score": 0.3,
         "audio_energy": 0.35, "pacing_variance": 0.45, "error_penalty": 0.35,
         "target_score": 0.57},
        {"clip_count": 3, "avg_shot_duration": 7.0, "motion_score": 0.2,
         "audio_energy": 0.25, "pacing_variance": 0.6, "error_penalty": 0.6,
         "target_score": 0.40},
        {"clip_count": 10, "avg_shot_duration": 2.2, "motion_score": 0.65,
         "audio_energy": 0.6, "pacing_variance": 0.22, "error_penalty": 0.1,
         "target_score": 0.82},
        {"clip_count": 6, "avg_shot_duration": 3.2, "motion_score": 0.5,
         "audio_energy": 0.48, "pacing_variance": 0.3, "error_penalty": 0.2,
         "target_score": 0.71},
    ]
    rows = labelled + [{"clip_count": 90 + i, "motion_score": 0.1} for i in range(3)]
    (ds_dir / "mixed.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows), encoding="utf-8"
    )
    monkeypatch.setattr(mt_api.trainer, "dataset_path", ds_dir)

    resp = await client.post(
        "/api/v1/model-training/run_pipeline",
        json={"model_type": "RANKING", "dataset_filename": "mixed.jsonl"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    metrics = resp.json()["model"]["metrics"]
    assert metrics["labelled_records"] == 6
    assert metrics["excluded_unlabelled_records"] == 3


def test_gap4_no_synthetic_label_formula_or_invented_frontend_scores():
    training_src = (REPO_ROOT / "backend/app/services/model_training.py").read_text()
    assert "0.78" not in training_src
    api_ts = (REPO_ROOT / "frontend/src/lib/api.ts").read_text()
    for invented in ("?? 85", "?? 75", "?? 92"):
        assert invented not in api_ts
    assert "score: number | null" in api_ts
    lumetri = (
        REPO_ROOT / "frontend/src/components/color/LumetriPanel.tsx"
    ).read_text()
    assert "mock" not in lumetri.lower()
    assert "motion_energy: 0.3" not in lumetri
    assert "getVisionAnalysis" in lumetri
    graphics = (
        REPO_ROOT
        / "frontend/src/components/graphics/EssentialGraphicsPanel.tsx"
    ).read_text()
    assert "Auto-captions generated" not in graphics
    assert "transcription_unavailable" in graphics


# ------------------------------------------------------- dataset / privacy


@pytest.mark.asyncio
async def test_gap4_dataset_requires_consent_and_anonymises(
    db_session, test_user, test_project
):
    from app.models.memory import EditorDecisionPattern
    from app.services.dataset_builder import DatasetBuilder
    from app.services.privacy import PrivacyManager

    db_session.add(
        EditorDecisionPattern(
            id=uuid.uuid4(),
            user_id=test_user.id,
            project_id=test_project.id,
            context_type="dialogue",
            decision_type="cut_on_beat",
            pattern_data={
                "email": "test@example.com",
                "user_id": str(test_user.id),
                "storage_key": "/srv/media/secret.mp4",
                "note": f"contact test@example.com about {test_project.id}",
                "pace": "fast",
            },
            confidence_score=0.9,
        )
    )
    tl = _timeline(
        test_project.id,
        {
            "tracks": [],
            "total_duration": 0,
            "metadata": {
                "director": {
                    "decisions": [
                        {"clip_id": "clip-123", "reason": "kept reaction shot"},
                        {"clip_id": "clip-456", "reason": ""},
                    ]
                }
            },
        },
    )
    db_session.add(tl)
    await db_session.commit()

    builder = DatasetBuilder(output_dir="/tmp/gap4-datasets")
    # Default is opt-out: extraction must refuse, not silently export.
    with pytest.raises(PermissionError):
        await builder.extract_user_training_records(db_session, test_user)

    await PrivacyManager().update_settings(
        db_session, test_user, ai_training_opt_in=True
    )
    records = await builder.extract_user_training_records(db_session, test_user)
    blob = json.dumps(records)
    assert "test@example.com" not in blob
    assert str(test_user.id) not in blob
    assert str(test_project.id) not in blob
    assert "secret.mp4" not in blob
    assert "clip-123" not in blob
    # Real director decision extracted; reason-less decision skipped.
    decisions = [r for r in records if r["source"] == "director_decision"]
    assert len(decisions) == 1
    assert decisions[0]["completion"] == "kept reaction shot"


def test_gap4_extract_timeline_decisions_is_real():
    from app.services.dataset_builder import DatasetBuilder

    records = DatasetBuilder.extract_timeline_decisions(
        [{"timeline_json": {"metadata": {"director": {"decisions": [
            {"clip_id": "a", "reason": "matched beat"},
        ]}}}}]
    )
    assert len(records) == 1
    assert records[0]["completion"] == "matched beat"


# ------------------------------------------------------------ styles clone


def test_gap4_style_timeline_built_from_real_cuts():
    from app.api.styles import build_timeline_from_cuts

    built = build_timeline_from_cuts(10.0, [2.5, 6.0], ["m1"])
    assert [s["duration"] for s in built["slots"]] == [2.5, 3.5, 4.0]
    clips = built["timeline"]["tracks"][0]["clips"]
    assert [c["timeline_start"] for c in clips] == [0.0, 2.5, 6.0]
    assert built["timeline"]["total_duration"] == 10.0
    # No cuts -> one slot spanning the real duration, not a fixed 3.0s slot.
    single = build_timeline_from_cuts(7.25, [], [])
    assert [s["duration"] for s in single["slots"]] == [7.25]


@pytest.mark.asyncio
async def test_gap4_style_clone_unprobeable_upload_fails_visibly(
    client, auth_headers
):
    resp = await client.post(
        "/api/v1/clone",
        files={"reference_video": ("ref.mp4", b"not a real video", "video/mp4")},
        data={"user_media_ids": ""},
        headers=auth_headers,
    )
    assert resp.status_code == 422, resp.text
    assert "style_clone_unavailable" in resp.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
async def test_gap4_style_clone_real_video_returns_real_timeline(
    client, auth_headers, tmp_path
):
    video = tmp_path / "ref.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=4:size=128x96:rate=10",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
        ],
        check=True, capture_output=True, timeout=60,
    )
    resp = await client.post(
        "/api/v1/clone",
        files={"reference_video": ("ref.mp4", video.read_bytes(), "video/mp4")},
        data={"user_media_ids": ""},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["timeline"] != []
    assert body["timeline"]["total_duration"] == pytest.approx(4.0, abs=0.2)
    assert sum(s["duration"] for s in body["media_slots"]) == pytest.approx(
        body["duration_seconds"], abs=0.01
    )


# ------------------------------------------------------ swarm / provider


@pytest.mark.asyncio
async def test_gap4_swarm_empty_selection_is_visible_error_not_intro_clip(
    monkeypatch,
):
    from app.services.swarm_orchestrator import (
        AgentPipelineMessage,
        MasterStoryEditorAgent,
        SwarmOrchestrator,
    )

    agent = MasterStoryEditorAgent()

    async def fake_llm(prompt, retries=2):
        return {"selected_clips": [], "narrative_arc": None}

    monkeypatch.setattr(agent, "call_llm", fake_llm)
    message = AgentPipelineMessage(
        project_id="p", timeline_state={}, metadata={}
    )
    with pytest.raises(RuntimeError, match="swarm_no_clips"):
        await agent.process(message)

    # Full swarm on missing media: visible failure state, zero invented clips.
    timeline = await SwarmOrchestrator().run_swarm(
        "gap4", file_path="/tmp/gap4-missing-video.mp4"
    )
    clips = [c for t in timeline.get("tracks", []) for c in t.get("clips", [])]
    assert clips == []
    assert timeline["status"] == "failed"
    assert timeline["agent_errors"]
    assert "swarm_failed" in timeline["error"]


@pytest.mark.asyncio
async def test_gap4_ai_provider_transcript_explicitly_unavailable(tmp_path):
    from app.services.ai_provider import ConfiguredAIProvider

    provider = ConfiguredAIProvider()
    missing = await provider.process_audio(str(tmp_path / "nope.wav"))
    assert missing["transcript"] is None
    assert missing["transcription_status"] == "unavailable"
    assert "transcription_unavailable" in missing["transcription_error"]

    real_file = tmp_path / "clip.bin"
    real_file.write_bytes(b"\x00" * 64)
    probed = await provider.process_audio(str(real_file))
    assert probed["transcript"] is None
    assert probed["transcription_status"] == "unavailable"
    assert provider.get_capabilities()["transcription"] == "unavailable"


# ------------------------------------------------------------------ rlhf


@pytest.mark.asyncio
async def test_gap4_correction_log_honest_naming_and_legacy_route(
    client, auth_headers
):
    status = await client.get("/api/v1/rlhf/status", headers=auth_headers)
    assert status.status_code == 200, status.text
    assert status.json()["system"] == "correction_log"
    assert status.json()["is_rlhf"] is False
    assert status.json()["automatic_retraining"] is False

    resp = await client.post(
        "/api/v1/rlhf/correction",
        json={
            "original_prompt": "cut intro",
            "ai_output": "deleted",
            "user_correction": "keep first 2s",
            "new_correct_output": "trimmed",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["system"] == "correction_log"

    from app.services.rlhf_learning_loop import (
        ContinuousLearningEngine,
        CorrectionLogEngine,
        get_correction_log_engine,
        get_learning_engine,
    )

    assert ContinuousLearningEngine is CorrectionLogEngine
    assert get_learning_engine() is get_correction_log_engine()


@pytest.mark.asyncio
async def test_gap4_smart_crop_and_blurry_require_real_analysis(
    client, db_session, auth_headers, test_project
):
    tl = _timeline(test_project.id)
    db_session.add(tl)
    await db_session.commit()
    for prompt, code in (
        ("smart crop on the speaker", "smart_crop_unavailable"),
        ("remove blurry shots", "blurry_shot_removal_unavailable"),
    ):
        resp = await client.post(
            f"/api/v1/projects/{test_project.id}/ai-director/prompt",
            json={"prompt": prompt, "timeline_id": str(tl.id)},
            headers=auth_headers,
        )
        assert resp.status_code == 501, resp.text
        assert code in resp.json()["detail"]


@pytest.mark.asyncio
async def test_gap4_blurry_removal_really_removes_matching_clips(
    client, db_session, auth_headers, test_project
):
    timeline_json = {
        "schema": "ai-video-director-timeline-v1",
        "tracks": [{
            "id": "v1", "type": "video",
            "clips": [
                {"id": "good", "source": {"storage_key": "a.mp4"},
                 "source_start": 0, "source_end": 2,
                 "timeline_start": 0, "timeline_duration": 2},
                {"id": "bad", "source": {"storage_key": "a.mp4"},
                 "source_start": 2, "source_end": 4,
                 "timeline_start": 2, "timeline_duration": 2},
            ],
        }],
        "total_duration": 4.0,
        "visual_analysis": {"shots": [
            {"start_time": 0.0, "end_time": 2.0, "sharpness_label": "crisp"},
            {"start_time": 2.0, "end_time": 4.0, "sharpness_label": "blurry"},
        ]},
    }
    tl = _timeline(test_project.id, timeline_json)
    db_session.add(tl)
    await db_session.commit()
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/ai-director/prompt",
        json={"prompt": "remove blurry shots", "timeline_id": str(tl.id)},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["engine"] == "rule_based_prompt_parser"
    clips = resp.json()["timeline_json"]["tracks"][0]["clips"]
    assert [c["id"] for c in clips] == ["good"]
