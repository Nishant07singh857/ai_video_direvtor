"""P1 AI Honesty Proof Tests: Phase 4, 7, 8, 19, 24-29, 36, 42, Social/Styles."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from app.models import MediaAsset, MediaStatus, MediaType, StoryCandidate, StoryStatus, VideoScene, VideoShot
from app.models.phase4 import KnowledgeNodeType, Timeline, TimelineStatus
from app.services.ai_critic import get_ai_critic_service
from app.services.ai_memory import format_context
from app.services.ai_provider import ConfiguredAIProvider
from app.services.cinematic_reasoning import get_cinematic_reasoning_engine
from app.services.knowledge_graph import get_knowledge_graph_service
from app.services.sequence_planner import get_sequence_planner_service
from app.services.shot_ranker import get_shot_ranker_service
from app.services.story_ranker import get_story_ranker_service
from app.services.swarm_orchestrator import BaseVideoAgent, SwarmOrchestrator


@pytest.mark.asyncio
async def test_p1_phase4_sequence_planner_story_shot_rankers_and_knowledge_graph(
    db_session, test_user, test_project
):
    media = MediaAsset(
        id=uuid.uuid4(),
        project_id=test_project.id,
        original_filename="scene.mp4",
        storage_key="projects/p1/scene.mp4",
        mime_type="video/mp4",
        media_type=MediaType.VIDEO,
        status=MediaStatus.READY,
        width=1920,
        height=1080,
        duration=12.0,
        file_size=4096,
        checksum="p1-scene-sha",
    )
    db_session.add(media)
    await db_session.flush()

    scene = VideoScene(
        id=uuid.uuid4(),
        media_asset_id=media.id,
        scene_index=0,
        start_time=0.0,
        end_time=6.0,
        label="Opening Interview",
        detection_method="scdet",
        confidence=0.9,
    )
    shot_good = VideoShot(
        id=uuid.uuid4(),
        media_asset_id=media.id,
        shot_index=0,
        start_time=0.0,
        end_time=4.0,
        duration=4.0,
        detection_method="scdet",
        confidence=0.95,
    )
    shot_orphan = VideoShot(
        id=uuid.uuid4(),
        media_asset_id=media.id,
        shot_index=15,
        start_time=8.0,
        end_time=8.3,
        duration=0.3,
        detection_method="scdet",
        confidence=0.2,
    )
    db_session.add_all([scene, shot_good, shot_orphan])

    rich_story = StoryCandidate(
        id=uuid.uuid4(),
        project_id=test_project.id,
        title="Complete Structured Cut",
        description="Structured chronological cut",
        narrative_arc={
            "structure": "chronological",
            "acts": [{"name": "Hook", "duration": 15, "shot_count": 2}],
            "themes": ["documentary"],
            "tone": "emotional",
            "total_shots": 2,
        },
        estimated_duration=45.0,
        confidence=0.85,
        status=StoryStatus.GENERATED,
    )
    empty_story = StoryCandidate(
        id=uuid.uuid4(),
        project_id=test_project.id,
        title="Empty Bare Cut",
        description="Bare shell",
        narrative_arc={},
        estimated_duration=0.0,
        confidence=0.0,
        status=StoryStatus.GENERATED,
    )
    db_session.add_all([rich_story, empty_story])
    await db_session.commit()

    # 1. StoryRanker uses real 0..1 rubric without 0.5 baseline or hardcoded 0.3 coverage
    story_scores = await get_story_ranker_service().rank_stories(test_project.id)
    by_story = {r.story_candidate_id: r for r in story_scores}
    assert by_story[empty_story.id].coherence_score == 0.0
    assert by_story[empty_story.id].footage_coverage_score == 0.0
    assert by_story[empty_story.id].composite_score < 0.2
    assert by_story[rich_story.id].composite_score > 0.7

    # 2. ShotRanker checks real VideoScene overlap + has 0.0 base for visual appeal with no keyframes
    shot_scores = await get_shot_ranker_service().rank_shots(test_project.id)
    by_shot = {s.video_shot_id: s for s in shot_scores}
    assert by_shot[shot_good.id].relevance_score > by_shot[shot_orphan.id].relevance_score
    assert by_shot[shot_good.id].visual_appeal == 0.0

    # 3. SequencePlanner runs without NameError (select + defaultdict imported cleanly)
    planned = await get_sequence_planner_service().plan_sequence(test_project.id, rich_story.id)
    assert planned.shot_count == 2
    assert planned.total_duration > 4.0

    # 4. KnowledgeGraph does NOT fabricate ENTITY nodes for keyframes
    await get_knowledge_graph_service().build_graph(test_project.id)
    graph = await get_knowledge_graph_service().get_graph(test_project.id)
    assert not any(n["node_type"] == KnowledgeNodeType.ENTITY.value for n in graph["nodes"])
    assert any(n["node_type"] == KnowledgeNodeType.SHOT.value for n in graph["nodes"])


@pytest.mark.asyncio
async def test_p1_critic_reasoning_memory_provider_swarm_and_training_honesty(
    client, db_session, auth_headers, test_project, tmp_path, monkeypatch
):
    # 1. Empty timeline critic & cinematic reasoning score 0.0 (never 85.0 or 92.0)
    empty_critic = await get_ai_critic_service().analyze({"tracks": [], "total_duration": 0.0})
    assert empty_critic.score == 0.0
    assert empty_critic.pacing_score == 0.0
    assert len(empty_critic.issues) == 1

    empty_cin = get_cinematic_reasoning_engine().analyze_timeline({"tracks": [], "total_duration": 0.0})
    assert empty_cin["score"] == 0.0

    # 2. AI Memory does NOT invent fake negative preferences when user recorded none
    ctx = format_context({"pacing_preference": "fast"}, [])
    assert "dislikes jump cuts" not in ctx
    assert "Negative Preferences" not in ctx

    # 3. Swarm / BaseVideoAgent & ConfiguredAIProvider fail cleanly instead of returning mock data
    with pytest.raises(RuntimeError, match="LLM is not configured"):
        await BaseVideoAgent().call_llm("test")

    prov = ConfiguredAIProvider()
    with pytest.raises(RuntimeError, match="Text generation requires a configured LLM"):
        await prov.generate_text("make an edit")

    # RLHF requires auth (401 unauth) and does not falsely claim automatic retraining
    assert (
        await client.post(
            "/api/v1/rlhf/correction",
            json={
                "original_prompt": "cut intro",
                "ai_output": "deleted",
                "user_correction": "keep first 2s",
                "new_correct_output": "trimmed",
            },
        )
    ).status_code == 401
    rlhf_resp = await client.post(
        "/api/v1/rlhf/correction",
        json={
            "original_prompt": "cut intro",
            "ai_output": "deleted",
            "user_correction": "keep first 2s",
            "new_correct_output": "trimmed",
        },
        headers=auth_headers,
    )
    assert rlhf_resp.status_code == 200
    assert "retraining" not in rlhf_resp.json()["message"].lower()

    gen_resp = await client.post(
        "/api/v1/ai-provider/generate_text",
        json={"prompt": "test prompt"},
        headers=auth_headers,
    )
    assert gen_resp.status_code == 503

    # Swarm does not synthesize fake {"start": 0, "end": 5, "reason": "fallback"} clips when agents fail
    swarm_tl = await SwarmOrchestrator().run_swarm("p1-test", file_path=str(tmp_path / "missing.mp4"))
    clips = [c for t in swarm_tl.get("tracks", []) for c in t.get("clips", [])]
    assert clips == []

    # 4. Removed hype auto-director endpoint returns 404
    assert (await client.get("/api/v1/auto-director/status", headers=auth_headers)).status_code == 404

    # 5. ModelTrainer rejects insufficient samples instead of injecting calibration_bootstrap
    from app.api import model_training as mt_api
    monkeypatch.setattr(mt_api.trainer, "dataset_path", tmp_path / "empty_ds")
    train_resp = await client.post(
        "/api/v1/model-training/run_pipeline",
        json={"model_type": "RANKING", "version": "v0.0.1"},
        headers=auth_headers,
    )
    assert train_resp.status_code == 400
    assert "Insufficient real training samples" in train_resp.json()["detail"]

    # 6. /ai-director/prompt rejects unrecognised directives (422) + /ai/style-by-mood persists to timeline
    tl = Timeline(
        id=uuid.uuid4(),
        project_id=test_project.id,
        version_number=1,
        timeline_json={
            "schema": "ai-video-director-timeline-v1",
            "tracks": [{"id": "v1", "type": "video", "clips": [{"id": "c1", "source": {"storage_key": "a.mp4"}, "source_start": 0, "source_end": 2, "timeline_start": 0, "timeline_duration": 2}]}],
            "total_duration": 2.0,
        },
        total_duration=2.0,
        status=TimelineStatus.DRAFT,
    )
    db_session.add(tl)
    await db_session.commit()

    bad_prompt = await client.post(
        f"/api/v1/projects/{test_project.id}/ai-director/prompt",
        json={"prompt": "flibbertigibbet quantum sparkle", "timeline_id": str(tl.id)},
        headers=auth_headers,
    )
    assert bad_prompt.status_code == 422

    mood_resp = await client.post(
        "/api/v1/ai/style-by-mood",
        json={"project_id": str(test_project.id), "mood": "cinematic"},
        headers=auth_headers,
    )
    assert mood_resp.status_code == 200
    assert mood_resp.json()["applied"] is True
    await db_session.refresh(tl)
    assert tl.timeline_json["style"]["mood"] == "cinematic"
