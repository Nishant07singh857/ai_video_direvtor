"""Kami fix B: captions setup, perception ONNX setup, health labels, demo seed.

Model boundaries are mocked ONLY where labelled (fake WhisperModel /
fake onnxruntime session returning a fixed tensor): the surrounding
flow -- ffmpeg audio extraction, SRT writing, YOLO output parsing,
salience hook/climax assignment, seed file generation -- is real.
No caption/detection text is fabricated by product code; mocked
segments exist solely inside these tests.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import shutil
import subprocess
import sys
import types
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
FFMPEG = shutil.which("ffmpeg")


def _load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- health

def test_database_type_label_is_actual_not_hardcoded():
    from app.core.observability import database_type_label

    assert database_type_label("sqlite+aiosqlite:///./dev.db") == {
        "database_type": "sqlite", "database_label": "SQLite (local)"}
    assert database_type_label(
        "postgresql+asyncpg://u:p@host/db")["database_label"] == "PostgreSQL"
    # Credentials/host never leak into the label payload.
    assert "secret" not in str(database_type_label(
        "postgresql+asyncpg://u:secret@host/db"))


async def test_health_db_reports_sqlite_label_in_local_setup(client):
    resp = await client.get("/api/v1/health/db")
    assert resp.status_code == 200
    body = resp.json()
    assert body["database"] == "connected"
    assert body["database_type"] == "sqlite"
    assert body["database_label"] == "SQLite (local)"

    deep = await client.get("/api/v1/health")
    db = deep.json()["checks"]["database"]
    assert db["database_type"] == "sqlite"
    assert db["database_label"] == "SQLite (local)"


async def test_health_redis_optional_down_is_degraded_not_unhealthy(
        client, monkeypatch):
    async def fake_redis():
        return {"ok": False, "status": "unavailable_optional",
                "required": False, "optional": True,
                "detail": "Redis optional hai (Celery off, sync fallback)"}

    monkeypatch.setattr("app.api.health.check_redis", fake_redis)
    resp = await client.get("/api/v1/health/redis")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded_optional"
    assert body["optional"] is True and body["required"] is False


def test_landing_page_uses_backend_health_labels():
    page = (ROOT / "frontend/src/app/page.tsx").read_text()
    assert "title: 'PostgreSQL'" not in page
    assert "database_label" in page
    assert "degraded_optional" in page
    assert "Redis (optional)" in page


# -------------------------------------------------------------- captions

def _make_clip(path: Path) -> None:
    subprocess.run(
        [FFMPEG, "-y", "-f", "lavfi", "-i",
         "color=c=0x224466:size=640x360:rate=30",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
         "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True)


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")
async def test_captions_disabled_by_default_never_loads_model(
        tmp_path, monkeypatch):
    """Default flow: transcription off -> honest unavailable, no model."""
    constructed = []

    class FakeWhisperModel:  # mocked model boundary (must stay unused)
        def __init__(self, *a, **k):
            constructed.append((a, k))

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = FakeWhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.delenv("TRANSCRIPTION_ENABLED", raising=False)

    clip = tmp_path / "clip.mp4"
    _make_clip(clip)
    from video_engine.audio.speech import transcribe_video

    result = await transcribe_video(video_path=str(clip))
    assert result["status"] == "unavailable"
    assert result["segments"] == []
    assert "TRANSCRIPTION_ENABLED" in result["error"]
    assert constructed == []  # nothing downloaded/loaded implicitly


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")
async def test_captions_flow_with_mocked_whisper_boundary(
        tmp_path, monkeypatch):
    """Opt-in flow end-to-end except the model itself (mocked boundary).

    Real: ffmpeg audio extraction from a real clip, segment mapping,
    SRT writing.  Mocked: WhisperModel.transcribe returning fixed
    segments -- product code invents no caption text of its own.
    """
    class FakeWord:
        def __init__(self, word, start, end):
            self.word, self.start, self.end = word, start, end

    class FakeSegment:
        start, end = 0.0, 1.8
        text = " Namaste doston, ye test caption hai "
        avg_logprob = -0.2
        words = [FakeWord("Namaste", 0.0, 0.6), FakeWord("doston", 0.6, 1.2)]

    class FakeWhisperModel:  # mocked model boundary
        def __init__(self, model_size, device=None, compute_type=None):
            self.model_size = model_size

        def transcribe(self, audio, language=None, word_timestamps=False):
            # Waveform array, not a path: PyAV decode is bypassed
            # (older PyAV crashed faster-whisper decode, 2026-12-27).
            import numpy as np

            assert isinstance(audio, np.ndarray) and audio.size > 0
            info = SimpleNamespace(language="hi", duration=2.0)
            return iter([FakeSegment()]), info

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = FakeWhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.setenv("TRANSCRIPTION_ENABLED", "true")
    monkeypatch.setenv("TRANSCRIPTION_MODEL_SIZE", "tiny")

    clip = tmp_path / "clip.mp4"
    _make_clip(clip)
    srt = tmp_path / "subs.srt"
    from video_engine.audio.speech import transcribe_video

    result = await transcribe_video(video_path=str(clip),
                                    srt_output_path=str(srt))
    assert result["status"] == "completed"
    assert result["language"] == "hi"
    assert result["segments"][0]["text"] == \
        "Namaste doston, ye test caption hai"
    assert result["segments"][0]["words"][0]["word"] == "Namaste"
    srt_text = srt.read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:01,800" in srt_text
    assert "Namaste doston" in srt_text


def test_whisper_download_script_check_and_env(tmp_path):
    script = _load_script("download_whisper_model")
    dest = tmp_path / "tiny"
    assert script.model_status(dest)["complete"] is False
    # --check downloads nothing.
    assert script.main(["--check", "--size", "tiny",
                        "--dest", str(dest)]) == 0
    assert not dest.exists()
    lines = script.env_lines(dest, "tiny")
    assert "TRANSCRIPTION_ENABLED=true" in lines
    assert any(line.startswith("TRANSCRIPTION_MODEL_SIZE=") for line in lines)
    # tiny model.bin hash pinned from the live-proven download.
    assert script.PINNED_SHA256[("tiny", "model.bin")].startswith("dcb76c65")
    assert script.SIZES[2] == "small"  # Hindi-usable default size exists


# ------------------------------------------------------------ perception

def test_perception_download_script_pinned_and_check(tmp_path):
    script = _load_script("download_perception_model")
    for spec in script.MODELS.values():
        assert spec["url"].startswith("https://huggingface.co/")
        assert len(spec["sha256"]) == 64
    status = script.model_status(tmp_path)
    assert all(not row["present"] for row in status)
    assert script.main(["--check", "--dest", str(tmp_path)]) == 0
    assert list(tmp_path.iterdir()) == []  # check downloaded nothing


def test_perception_download_sha_mismatch_keeps_nothing(tmp_path, monkeypatch):
    script = _load_script("download_perception_model")

    def fake_urlretrieve(url, filename):  # mocked network boundary
        Path(filename).write_bytes(b"not a real model")
        return filename, None

    monkeypatch.setattr(script.urllib.request, "urlretrieve",
                        fake_urlretrieve)
    with pytest.raises(SystemExit, match="sha256 mismatch"):
        script.download("yolov10n", tmp_path)
    assert list(tmp_path.iterdir()) == []  # no partial/corrupt model kept


def test_onnx_detector_with_mocked_runtime_session(tmp_path, monkeypatch):
    """Real YOLOv10 output parsing; onnxruntime session is the mock."""
    import numpy as np

    model_file = tmp_path / "yolov10n.onnx"
    model_file.write_bytes(b"placeholder")  # session is mocked, not loaded

    class FakeSession:  # mocked model boundary
        def get_inputs(self):
            return [SimpleNamespace(name="images")]

        def run(self, _outputs, feed):
            tensor = feed["images"]
            assert tensor.shape == (1, 3, 640, 640)
            # YOLOv10 [1,300,6]: x1,y1,x2,y2,conf,class (15=cat, 0=person)
            out = np.zeros((1, 300, 6), dtype=np.float32)
            out[0, 0] = [64, 64, 320, 448, 0.87, 15]
            out[0, 1] = [384, 128, 576, 576, 0.66, 0]
            out[0, 2] = [0, 0, 32, 32, 0.10, 2]  # below threshold
            return [out]

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.__spec__ = importlib.machinery.ModuleSpec("onnxruntime", None)
    fake_ort.InferenceSession = lambda *a, **k: FakeSession()
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    from PIL import Image

    frame = tmp_path / "frame.jpg"
    Image.new("RGB", (640, 640), (90, 140, 200)).save(frame)

    from app.services.perception_service import OnnxYoloDetector, SampledFrame

    detector = OnnxYoloDetector(model_path=str(model_file))
    detections = detector.detect([SampledFrame(timestamp=2.0,
                                               path=str(frame))])
    assert [(d.label, d.confidence) for d in detections] == [
        ("cat", 0.87), ("person", 0.66)]
    assert detections[0].bbox["x_min"] == pytest.approx(0.1, abs=0.01)
    assert detections[0].start_time == 2.0


def test_content_aware_hook_climax_from_perception_evidence():
    """Hook/climax follow perception salience, not mere position."""
    from app.services.sequence_planner import (
        assign_salience_roles, compute_shot_salience)

    asset_id = uuid.uuid4()
    shots = [SimpleNamespace(id=uuid.uuid4(), media_asset_id=asset_id,
                             start_time=i * 10.0, end_time=(i + 1) * 10.0)
             for i in range(5)]
    events = [
        # Shot 2 (index 1): on-screen text -> strong hook signal.
        {"kind": "ocr_text", "text": "SALE 50% OFF", "confidence": 0.9,
         "media_asset_id": str(asset_id), "start_time": 12.0},
        # Shot 4 (index 3): dense detections + dialogue -> climax,
        # even though positionally climax would be later/elsewhere.
        *[{"kind": "object_detection", "label": label, "confidence": 0.85,
           "media_asset_id": str(asset_id), "start_time": 31.0 + i}
          for i, label in enumerate(["person", "cat", "dog", "car"])],
        {"kind": "transcript", "text": "ye hai asli pal",
         "confidence": 0.9, "media_asset_id": str(asset_id),
         "start_time": 35.0},
    ]
    salience = compute_shot_salience(shots, events)
    plan = [{"video_shot_id": str(s.id), "role": "development",
             "confidence": 0.7} for s in shots]
    assert assign_salience_roles(plan, salience) is True
    roles = [p["role"] for p in plan]
    assert roles[3] == "climax"
    assert roles[1] == "hook"
    assert roles[4] == "resolution"
    assert "Perception salience climax" in plan[3]["reasoning"]

    # No evidence -> positional roles kept, honestly reported.
    empty = compute_shot_salience(shots, [])
    plan2 = [{"video_shot_id": str(s.id), "role": "development"}
             for s in shots]
    assert assign_salience_roles(plan2, empty) is False


def test_integrations_perception_detail_is_honest():
    from app.api.integrations import build_integrations_status

    status = build_integrations_status({})
    perception = status["integrations"]["perception"]
    if perception["status"] == "unavailable":
        assert "download_perception_model.py" in perception["detail"]
    transcription = status["integrations"]["transcription"]
    if transcription["status"] == "disabled":
        assert "download_whisper_model.py" in transcription["detail"]


# ------------------------------------------------------------------ seed

@pytest.mark.skipif(not FFMPEG, reason="ffmpeg required")
async def test_demo_seed_creates_timeline_with_real_clips(db_session):
    from sqlalchemy import select

    from app.core.timeline import validate_timeline
    from app.models.media import MediaAsset
    from app.models.phase4 import Timeline
    from app.services.demo_seed import seed_demo_project
    from app.services.storage import get_storage_service

    result = await seed_demo_project(db_session)
    assert result["created"] is True
    assert result["clip_count"] == 3
    assert result["total_duration"] == pytest.approx(12.0)

    timeline = (await db_session.execute(
        select(Timeline).where(
            Timeline.id == uuid.UUID(result["timeline_id"])))
    ).scalar_one()
    assert validate_timeline(timeline.timeline_json) == []
    clips = timeline.timeline_json["tracks"][0]["clips"]
    assert [c["properties"]["role"] for c in clips] == [
        "hook", "development", "climax"]
    assert timeline.timeline_json["graphics_layers"]  # title + caption

    storage = get_storage_service()
    assets = (await db_session.execute(
        select(MediaAsset).where(
            MediaAsset.project_id == uuid.UUID(result["project_id"])))
    ).scalars().all()
    assert len(assets) == 3
    for asset in assets:
        path = Path(storage.get_path(asset.storage_key))
        assert path.is_file() and path.stat().st_size == asset.file_size > 0
        assert asset.status.value == "ready"

    # Idempotent: second run returns the same project, no duplicates.
    again = await seed_demo_project(db_session)
    assert again["created"] is False
    assert again["project_id"] == result["project_id"]

    # Force recreates.
    forced = await seed_demo_project(db_session, force=True)
    assert forced["created"] is True
    assert forced["project_id"] != result["project_id"]
