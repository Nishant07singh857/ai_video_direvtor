"""Phase 2 storyline x perception integration tests (Team B).

Perception events seeded in the DB must flow into story candidates
(real entities / OCR text / timestamps, mode-labelled), sequence roles
must follow perception salience instead of pure position, the LLM story
writer must be grounding-validated (hallucinations rejected, fallback
deterministic), LLM-off must make no transport call, and the swarm route
must degrade honestly (501, no fake clips) when the LLM is off.

Seeding uses Team A's PerceptionEvent model when importable; otherwise a
raw perception_events table with the contract columns is created so the
defensive raw-SQL loader path is exercised instead of skipping.
"""

import json
import uuid

import pytest
from sqlalchemy import select, text as sql_text

from app.core.config import settings
from app.models import StoryCandidate, TranscriptSegment, VideoShot
from app.services import story_generator as story_generator_module
from app.services.sequence_planner import SequencePlannerService
from app.services.story_generator import StoryGeneratorService

PREFIX = settings.API_V1_PREFIX

# (kind, label, text, confidence, start, end, shot_index)
EVENTS = [
    ("object_detection", "wooden bridge", None, 0.88, 6.0, 9.0, 1),
    ("object_detection", "red bicycle", None, 0.93, 11.0, 14.0, 2),
    ("ocr_text", "sign", "RIVERSIDE MARKET", 0.91, 12.0, 13.0, 2),
    ("transcript", "speaker_1", "we found the red bicycle", 0.95, 11.0, 14.0, 2),
    ("object_detection", "person", None, 0.70, 16.0, 18.0, 3),
]


async def _seed_shots(db_session, media):
    shots = []
    for i in range(4):
        shot = VideoShot(
            id=uuid.uuid4(), media_asset_id=media.id, shot_index=i,
            start_time=i * 5.0, end_time=(i + 1) * 5.0, duration=5.0,
            detection_method="scdet", confidence=0.9,
        )
        shots.append(shot)
    db_session.add_all(shots)
    await db_session.commit()
    return shots


async def _seed_perception(db_session, project, media, shots):
    """Seed perception_events via Team A's model, else raw contract table."""
    try:
        from app.models.perception import PerceptionEvent
    except Exception:
        try:
            from app.models import PerceptionEvent  # type: ignore
        except Exception:
            PerceptionEvent = None
    if PerceptionEvent is not None:
        rows = []
        for kind, label, text_value, conf, start, end, shot_idx in EVENTS:
            values = {
                "id": uuid.uuid4(), "project_id": project.id,
                "media_asset_id": media.id, "shot_id": shots[shot_idx].id,
                "kind": kind, "event_type": kind, "label": label,
                "text": text_value, "confidence": conf,
                "start_time": start, "end_time": end,
                "source": "manual", "model_name": "test-seed",
            }
            columns = {c.name for c in PerceptionEvent.__table__.columns}
            rows.append(PerceptionEvent(
                **{k: v for k, v in values.items() if k in columns}
            ))
        db_session.add_all(rows)
        await db_session.commit()
        return "model"
    await db_session.execute(sql_text(
        "CREATE TABLE IF NOT EXISTS perception_events ("
        "id TEXT, project_id TEXT, media_asset_id TEXT, shot_id TEXT, "
        "kind TEXT, label TEXT, text TEXT, confidence REAL, "
        "start_time REAL, end_time REAL, source TEXT, model_name TEXT)"
    ))
    for kind, label, text_value, conf, start, end, shot_idx in EVENTS:
        await db_session.execute(
            sql_text(
                "INSERT INTO perception_events VALUES "
                "(:id, :pid, :mid, :sid, :kind, :label, :text, :conf, "
                ":start, :end, 'manual', 'test-seed')"
            ),
            {
                "id": str(uuid.uuid4()), "pid": str(project.id),
                "mid": str(media.id), "sid": str(shots[shot_idx].id),
                "kind": kind, "label": label, "text": text_value,
                "conf": conf, "start": start, "end": end,
            },
        )
    await db_session.commit()
    return "raw_table"


def _enable_llm(monkeypatch):
    monkeypatch.setattr(settings, "LLM_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_API_URL", "http://llm.invalid/v1")
    monkeypatch.setattr(settings, "LLM_MODEL", "test-model")


@pytest.mark.asyncio
async def test_perception_events_ground_candidate(
    db_session, test_project, test_media
):
    shots = await _seed_shots(db_session, test_media)
    await _seed_perception(db_session, test_project, test_media, shots)

    candidates = await StoryGeneratorService().generate_stories(test_project.id)
    assert candidates
    lead = candidates[0]
    arc = lead.narrative_arc
    assert arc["mode"] == "deterministic_grounded_perception", arc
    # Real entity + real OCR text surface in the candidate itself.
    blob = json.dumps({"title": lead.title, "description": lead.description, "arc": arc})
    assert "red bicycle" in blob
    assert "RIVERSIDE MARKET" in blob
    assert "red bicycle" in arc["entities"]
    assert "RIVERSIDE MARKET" in arc["grounded_texts"]
    # Acts reference real event timestamps and the shot they fall in.
    act_timestamps = [ts for act in arc["acts"] for ts in act.get("timestamps", [])]
    assert 11.0 in act_timestamps and 12.0 in act_timestamps
    assert str(shots[2].id) in arc["source_shot_ids"]
    # Structural candidates are enriched + labelled too, not template-only.
    for candidate in candidates:
        assert candidate.narrative_arc["mode"] == "deterministic_grounded_perception"
        assert "red bicycle" in candidate.narrative_arc["entities"]


@pytest.mark.asyncio
async def test_salience_roles_beat_position(db_session, test_project, test_media):
    shots = await _seed_shots(db_session, test_media)
    await _seed_perception(db_session, test_project, test_media, shots)
    candidates = await StoryGeneratorService().generate_stories(test_project.id)

    planned = await SequencePlannerService().plan_sequence(
        test_project.id, candidates[0].id
    )
    assert planned.mode == "perception_salience"
    roles = {str(p["video_shot_id"]): p["role"] for p in planned.story_shots}
    # Densest evidence (detection + OCR + dialogue) is the climax, even
    # though position alone would put climax/resolution at the tail.
    assert roles[str(shots[2].id)] == "climax", roles
    # Hook is the salient early shot (wooden bridge), not merely shot 0.
    assert roles[str(shots[1].id)] == "hook", roles
    assert roles[str(shots[3].id)] == "resolution", roles
    climax_plan = next(
        p for p in planned.story_shots if str(p["video_shot_id"]) == str(shots[2].id)
    )
    assert "salience" in climax_plan["reasoning"]
    assert "red bicycle" in climax_plan["reasoning"]


@pytest.mark.asyncio
async def test_no_perception_positional_fallback_and_source_mode(
    db_session, test_project, test_media, monkeypatch
):
    await _seed_shots(db_session, test_media)

    async def _must_not_call(prompt):
        raise AssertionError("LLM transport called while LLM is off")

    monkeypatch.setattr(story_generator_module, "_call_llm", _must_not_call)
    candidates = await StoryGeneratorService().generate_stories(test_project.id)
    assert candidates
    for candidate in candidates:
        assert candidate.narrative_arc["mode"] == "deterministic_source_grounded"

    planned = await SequencePlannerService().plan_sequence(
        test_project.id, candidates[0].id
    )
    assert planned.mode == "positional"
    roles = [p["role"] for p in planned.story_shots]
    assert roles[0] == "hook"
    assert roles[-1] == "resolution"


@pytest.mark.asyncio
async def test_llm_hallucinated_entity_rejected(
    db_session, test_project, test_media, monkeypatch
):
    shots = await _seed_shots(db_session, test_media)
    await _seed_perception(db_session, test_project, test_media, shots)
    _enable_llm(monkeypatch)

    async def fake_call_llm(prompt):
        assert "red bicycle" in prompt  # grounded events JSON was sent
        return {
            "title": "The Spaceship Landing",
            "description": "A spaceship arrives.",
            "themes": ["spaceship"],
            "acts": [{
                "title": "Arrival",
                "narration": "A spaceship lands by the market.",
                "shot_ids": [str(shots[2].id)],
                "timestamps": [11.0],
                "entities": ["spaceship"],
            }],
        }

    monkeypatch.setattr(story_generator_module, "_call_llm", fake_call_llm)
    candidates = await StoryGeneratorService().generate_stories(test_project.id)
    lead = candidates[0]
    assert lead.narrative_arc["mode"] == "deterministic_grounded_perception"
    assert "hallucinated_entity:spaceship" in lead.narrative_arc["llm_fallback_reason"]
    assert all(c.narrative_arc["mode"] != "llm_grounded" for c in candidates)
    # The hallucination survives only in the rejection audit reason, never
    # in the story content itself.
    assert "spaceship" not in (lead.title + lead.description).lower()
    assert "spaceship" not in json.dumps(lead.narrative_arc["acts"]).lower()
    assert "spaceship" not in lead.narrative_arc["entities"]


@pytest.mark.asyncio
async def test_llm_invalid_output_and_bad_shot_rejected(
    db_session, test_project, test_media, monkeypatch
):
    shots = await _seed_shots(db_session, test_media)
    await _seed_perception(db_session, test_project, test_media, shots)
    _enable_llm(monkeypatch)

    async def fake_call_llm(prompt):
        return {
            "title": "Invented",
            "acts": [{
                "title": "Nope", "narration": "Nowhere.",
                "shot_ids": [str(uuid.uuid4())],  # not a real project shot
                "timestamps": [999.0],  # not a real boundary
                "entities": ["red bicycle"],
            }],
        }

    monkeypatch.setattr(story_generator_module, "_call_llm", fake_call_llm)
    candidates = await StoryGeneratorService().generate_stories(test_project.id)
    lead = candidates[0]
    assert lead.narrative_arc["mode"] == "deterministic_grounded_perception"
    reason = lead.narrative_arc["llm_fallback_reason"]
    assert "hallucinated_shot_id" in reason
    assert "hallucinated_timestamp" in reason


@pytest.mark.asyncio
async def test_llm_grounded_story_accepted_and_labelled(
    db_session, test_project, test_media, monkeypatch
):
    shots = await _seed_shots(db_session, test_media)
    await _seed_perception(db_session, test_project, test_media, shots)
    _enable_llm(monkeypatch)

    async def fake_call_llm(prompt):
        return {
            "title": "The Red Bicycle at Riverside Market",
            "description": "A red bicycle is found at the market.",
            "themes": ["red bicycle"],
            "acts": [
                {
                    "title": "The bridge", "narration": "Crossing the wooden bridge.",
                    "shot_ids": [str(shots[1].id)], "timestamps": [6.0],
                    "entities": ["wooden bridge"],
                },
                {
                    "title": "The find",
                    "narration": "We found the red bicycle under the RIVERSIDE MARKET sign.",
                    "shot_ids": [str(shots[2].id)], "timestamps": [11.0, 12.0],
                    "entities": ["red bicycle", "RIVERSIDE MARKET"],
                },
            ],
        }

    monkeypatch.setattr(story_generator_module, "_call_llm", fake_call_llm)
    candidates = await StoryGeneratorService().generate_stories(test_project.id)
    lead = candidates[0]
    assert lead.narrative_arc["mode"] == "llm_grounded"
    assert lead.title == "The Red Bicycle at Riverside Market"
    assert lead.narrative_arc["source_shot_ids"] == [
        str(shots[1].id), str(shots[2].id)
    ]

    # Sequence planning follows the LLM acts' shot order.
    planned = await SequencePlannerService().plan_sequence(
        test_project.id, lead.id
    )
    assert [str(p["video_shot_id"]) for p in planned.story_shots] == [
        str(shots[1].id), str(shots[2].id)
    ]


@pytest.mark.asyncio
async def test_llm_off_deterministic_no_transport_call(
    db_session, test_project, test_media, monkeypatch
):
    shots = await _seed_shots(db_session, test_media)
    await _seed_perception(db_session, test_project, test_media, shots)
    assert not settings.LLM_ENABLED  # conftest default

    async def _must_not_call(prompt):
        raise AssertionError("LLM transport called while LLM is off")

    monkeypatch.setattr(story_generator_module, "_call_llm", _must_not_call)
    candidates = await StoryGeneratorService().generate_stories(test_project.id)
    lead = candidates[0]
    assert lead.narrative_arc["mode"] == "deterministic_grounded_perception"
    assert lead.narrative_arc["llm_status"] == "disabled"


@pytest.mark.asyncio
async def test_swarm_route_honest_when_llm_off(
    client, auth_headers, test_project, test_media, db_session
):
    await _seed_shots(db_session, test_media)
    assert not settings.LLM_ENABLED
    response = await client.post(
        f"{PREFIX}/projects/{test_project.id}/ai-director/swarm",
        headers=auth_headers, json={},
    )
    assert response.status_code == 501, response.text
    detail = response.json()["detail"]
    assert detail["mode"] == "swarm_unavailable_llm_not_configured"
    assert detail["status"] == "degraded"
    assert detail["clips"] == [] and detail["clip_count"] == 0
    assert "ai-director/analyze" in detail["error"]


@pytest.mark.asyncio
async def test_transcript_only_grounds_source_mode(
    db_session, test_project, test_media
):
    """No perception run yet: real transcript text still grounds the lead
    candidate, labelled source-grounded (not perception)."""
    shots = await _seed_shots(db_session, test_media)
    db_session.add(TranscriptSegment(
        id=uuid.uuid4(), media_asset_id=test_media.id,
        start_time=11.0, end_time=14.0,
        text="we found the red bicycle", confidence=0.95,
        speaker_id="speaker_1",
    ))
    await db_session.commit()

    candidates = await StoryGeneratorService().generate_stories(test_project.id)
    lead = candidates[0]
    # Summary-merged transcript segments are evidence, but with no
    # perception-table rows the mode must not claim perception.
    assert lead.narrative_arc["mode"] == "deterministic_source_grounded"
    assert "red bicycle" in json.dumps(lead.narrative_arc)
    stored = (await db_session.execute(
        select(StoryCandidate).where(StoryCandidate.id == lead.id)
    )).scalar_one()
    assert stored.narrative_arc["mode"] == "deterministic_source_grounded"
    assert shots  # seeded shots used by generation


@pytest.mark.asyncio
async def test_full_pipeline_timeline_labelled_perception(
    db_session, test_user, test_project, test_media
):
    """End to end: perception evidence -> selected story -> timeline
    metadata honestly labelled deterministic_grounded_perception."""
    from app.services.ai_director import AIDirectorService

    shots = await _seed_shots(db_session, test_media)
    await _seed_perception(db_session, test_project, test_media, shots)
    result = await AIDirectorService().run_full_pipeline(
        test_project.id, test_user.id
    )
    assert result.success, [(s.stage, s.error) for s in result.stages]
    director = result.timeline["metadata"]["director"]
    assert director["mode"] == "deterministic_grounded_perception", director
    assert "red bicycle" in director["entities"]
    assert director["sequence_mode"] == "perception_salience"
    assert result.selected_story["mode"] == "deterministic_grounded_perception"
