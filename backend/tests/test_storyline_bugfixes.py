"""Regression tests for storyline bugs found in the 2026-12-21 live E2E run.

1. GET ai-director/status 500: StoryRankerService had no get_rankings().
2. Re-running media analysis duplicated shots/scenes/audio/keyframes/jobs,
   after which KG/audio/results reads raised MultipleResultsFound.
3. GET /analysis/media/{id}/keyframes 500: Keyframe has no shot_index.

Also covers candidate source-shot linkage persisted in narrative_arc JSON.
Detectors/analyzers are faked; the DB writes under test are real.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models import (
    AnalysisJob,
    AudioAnalysis,
    Keyframe,
    StoryCandidate,
    TranscriptSegment,
    VideoScene,
    VideoShot,
)
from app.services import media_analysis as media_analysis_module
from app.services.ai_director import AIDirectorService
from app.services.media_analysis import MediaAnalysisService
from app.services.story_ranker import StoryRankerService
from video_engine.audio.speech import SpeechRecognitionStatus
from video_engine.shots.detector import ShotBoundary

PREFIX = settings.API_V1_PREFIX


class _FakeShotDetector:
    async def detect_shots(self, file_path):
        return [
            ShotBoundary(start_time=0.0, end_time=6.0, duration=6.0,
                         shot_index=0, detection_method="fake", confidence=0.9),
            ShotBoundary(start_time=6.0, end_time=12.0, duration=6.0,
                         shot_index=1, detection_method="fake", confidence=0.8),
        ]


class _FakeSceneAnalyzer:
    async def analyze(self, video_path=None, shot_boundaries=None):
        return [{
            "start_time": 0.0, "end_time": 12.0, "scene_index": 0,
            "label": "Scene 0", "description": None, "confidence": 0.9,
            "detection_method": "fake",
        }]


class _FakeSpeechAnalyzer:
    is_available = True

    async def transcribe(self, file_path):
        return SimpleNamespace(
            status=SpeechRecognitionStatus.COMPLETED,
            segments=[{
                "start_time": 0.0, "end_time": 3.0, "text": "hello world",
                "confidence": 0.95, "speaker_id": "speaker_1",
            }],
        )


class _FakeKeyframeExtractor:
    async def extract_keyframes_for_shot(self, video_path, shot_start,
                                         shot_end, shot_index, output_dir):
        # Same storage_key on every run: re-runs must replace, not collide.
        return [SimpleNamespace(
            timestamp=shot_start + 1.0, frame_index=shot_index * 24,
            storage_key=f"kf_{shot_index}.jpg", width=640, height=360,
        )]


class _FakeAudioAnalyzer:
    async def analyze(self, file_path):
        return SimpleNamespace(
            has_audio=True, audio_streams=1, sample_rate=48000, channels=1,
            codec="aac", bitrate=128000, duration=12.0,
        )


def _make_service(monkeypatch):
    monkeypatch.setattr(media_analysis_module, "ShotDetector", _FakeShotDetector)
    monkeypatch.setattr(
        media_analysis_module, "get_scene_analyzer", lambda: _FakeSceneAnalyzer()
    )
    monkeypatch.setattr(
        media_analysis_module, "get_speech_analyzer", lambda: _FakeSpeechAnalyzer()
    )
    service = MediaAnalysisService()
    service._keyframe_extractor = _FakeKeyframeExtractor()
    service._audio_analyzer = _FakeAudioAnalyzer()

    async def fake_metadata(file_path):
        return SimpleNamespace(
            duration=12.0, width=640, height=360, fps=24.0,
            video_codec="h264", audio_codec="aac", bitrate=1000000,
        )

    service._processor.extract_metadata = fake_metadata
    return service


async def _counts(db_session, media_id):
    counts = {}
    for name, model in [
        ("shots", VideoShot), ("scenes", VideoScene),
        ("keyframes", Keyframe), ("audio", AudioAnalysis),
        ("transcript", TranscriptSegment), ("jobs", AnalysisJob),
    ]:
        result = await db_session.execute(
            select(func.count(model.id)).where(model.media_asset_id == media_id)
        )
        counts[name] = result.scalar()
    return counts


@pytest.mark.asyncio
async def test_story_ranker_get_rankings_empty_project(test_project):
    """Bug 1: get_rankings exists and returns [] before any ranking."""
    assert await StoryRankerService().get_rankings(test_project.id) == []


@pytest.mark.asyncio
async def test_ai_director_status_empty_project(
    client, auth_headers, test_project
):
    """Bug 1: status endpoint is 200 (not 500) on an empty project."""
    response = await client.get(
        f"{PREFIX}/projects/{test_project.id}/ai-director/status",
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    stages = response.json()["stages"]
    assert stages["story_ranking"] == {"completed": False, "ranked": 0}
    assert stages["story_generation"]["candidates"] == 0


@pytest.mark.asyncio
async def test_analysis_rerun_is_idempotent_and_ai_director_succeeds(
    client, auth_headers, db_session, test_user, test_project, test_media,
    monkeypatch,
):
    """Bug 2 (+1, +3): analyze twice -> counts stable, director + reads OK."""
    service = _make_service(monkeypatch)

    first = await service.analyze_media(test_media.id)
    assert all(job["success"] for job in first["jobs"].values()), first
    counts_after_first = await _counts(db_session, test_media.id)
    assert counts_after_first == {
        "shots": 2, "scenes": 1, "keyframes": 2,
        "audio": 1, "transcript": 1, "jobs": 5,
    }

    second = await service.analyze_media(test_media.id)
    assert all(job["success"] for job in second["jobs"].values()), second
    assert await _counts(db_session, test_media.id) == counts_after_first

    # Bug 3: keyframes list derives shot_index from the related shot.
    response = await client.get(
        f"{PREFIX}/analysis/media/{test_media.id}/keyframes",
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    keyframes = response.json()["keyframes"]
    assert [k["shot_index"] for k in keyframes] == [0, 1]
    assert all(k["shot_id"] for k in keyframes)

    # Audio + results reads survive the re-run.
    for path in ("audio", "analysis/results"):
        response = await client.get(
            f"{PREFIX}/analysis/media/{test_media.id}/{path}",
            headers=auth_headers,
        )
        assert response.status_code == 200, (path, response.text)

    # AI Director succeeds after the re-run (previously KG stage failed
    # with MultipleResultsFound on duplicate audio rows).
    result = await AIDirectorService().run_full_pipeline(
        test_project.id, test_user.id
    )
    assert result.success, [(s.stage, s.error) for s in result.stages]

    # Bug 1: status + get_rankings reflect persisted ranked candidates.
    rankings = await StoryRankerService().get_rankings(test_project.id)
    assert rankings, "expected ranked story candidates after pipeline"
    assert [r["rank"] for r in rankings] == sorted(r["rank"] for r in rankings)
    assert rankings[0]["rank"] == 1

    response = await client.get(
        f"{PREFIX}/projects/{test_project.id}/ai-director/status",
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    story_ranking = response.json()["stages"]["story_ranking"]
    assert story_ranking["completed"] is True
    assert story_ranking["ranked"] == len(rankings)

    # Candidate source-shot linkage is persisted (narrative_arc JSON).
    shot_ids = {
        str(s.id)
        for s in (await db_session.execute(
            select(VideoShot).where(VideoShot.media_asset_id == test_media.id)
        )).scalars().all()
    }
    candidates = (await db_session.execute(
        select(StoryCandidate).where(StoryCandidate.project_id == test_project.id)
    )).scalars().all()
    assert candidates
    for candidate in candidates:
        source_shot_ids = candidate.narrative_arc.get("source_shot_ids")
        assert source_shot_ids, candidate.title
        assert set(source_shot_ids) <= shot_ids


@pytest.mark.asyncio
async def test_legacy_duplicate_audio_rows_do_not_500(
    client, auth_headers, db_session, test_media
):
    """Bug 2 defense: pre-fix duplicate audio rows read as latest, not 500."""
    for codec in ("aac", "mp3"):
        db_session.add(AudioAnalysis(
            media_asset_id=test_media.id, has_audio=True, audio_streams=1,
            sample_rate=48000, channels=1, codec=codec, duration=12.0,
            features={},
        ))
    await db_session.commit()

    for path in ("audio", "analysis/results"):
        response = await client.get(
            f"{PREFIX}/analysis/media/{test_media.id}/{path}",
            headers=auth_headers,
        )
        assert response.status_code == 200, (path, response.text)
