"""Perception-default/ONNX, content-aware storyline, Hindi script,
label mapping, synthesized music beds, LLM/HF config UX tests.

No real model is downloaded or run: ONNX parsing is tested with synthetic
tensors, detectors/transcriber/HF are injected/mocked at the boundary.
"""
import io
import uuid
import wave

import numpy as np
import pytest

from app.core.config import settings
from app.main import app
from app.models import PerceptionEvent
from app.models.media import MediaAsset, MediaStatus, MediaType
from app.services import auto_editor_service, perception_service
from app.services.hindi_script import normalize_hindi_script, urdu_to_devanagari
from app.services.music_bed_service import (
    list_music_beds,
    synthesize_music_bed_wav,
)
from app.services.perception_service import (
    Detection,
    PerceptionService,
    SampledFrame,
    apply_label_map,
    get_perception_service,
    parse_yolo_onnx_output,
    perception_status,
)
from app.services.storage import get_storage_service


# ---------------------------------------------------------------------------
# (2) Whisper Hindi script normalization + model size config
# ---------------------------------------------------------------------------

def test_urdu_script_hindi_becomes_devanagari():
    # Exact sentences from the live faster-whisper base run (2026-12-23).
    assert urdu_to_devanagari("پیڑوں پر برف چماک رہی تھی") == \
        "पेड़ों पर बर्फ़ चमक रही थी"
    assert urdu_to_devanagari("تبھی دور سے گھنٹیوں کی آواز آئی تن تن") == \
        "तभी दूर से घंटियों की आवाज़ आई टन टन"
    assert normalize_hindi_script("بچے جنگل میں کھیل رہے ہیں", "hi") == \
        "बच्चे जंगल में खेल रहे हैं"


def test_normalization_passthrough_cases():
    assert normalize_hindi_script("पेड़ों पर बर्फ़", "hi") == "पेड़ों पर बर्फ़"
    assert normalize_hindi_script("hello world", "en") == "hello world"
    # Non-Hindi/Urdu language: untouched even with Arabic script.
    assert normalize_hindi_script("پیڑوں", "ar") == "پیڑوں"
    # Opt-out.
    assert normalize_hindi_script("پیڑوں", "hi", enabled=False) == "پیڑوں"


def test_transcription_model_size_config_default_small():
    assert settings.TRANSCRIPTION_MODEL_SIZE == "small"
    status = perception_status()
    assert status["transcription"]["model_size"] == "small"
    assert status["transcription"]["normalize_hindi_script"] is True


# ---------------------------------------------------------------------------
# (1) Perception ON by default (auto), graceful status, ONNX parsing
# ---------------------------------------------------------------------------

def test_perception_on_by_default_with_clear_status(monkeypatch):
    assert settings.PERCEPTION_ENABLED is True
    monkeypatch.setattr(perception_service, "_module_available", lambda name: False)
    status = perception_status()
    assert status["enabled"] is True
    assert status["effective_available"] is False  # graceful, not fake
    assert status["yolo"]["available"] is False
    assert any("YOLO route available nahi" in n for n in status["notes"])
    assert "requirements-perception.txt" in status["install_hint"]


def test_parse_yolo_onnx_v10_output():
    out = np.zeros((1, 300, 6), dtype=np.float32)
    out[0, 0] = [100, 50, 300, 450, 0.87, 77]   # teddy bear
    out[0, 1] = [0, 0, 10, 10, 0.10, 0]         # below threshold
    dets = parse_yolo_onnx_output(
        out, scale=0.5, pad_x=0, pad_y=0, orig_width=1280, orig_height=960,
        confidence_threshold=0.25)
    assert len(dets) == 1
    label, conf, bbox = dets[0]
    assert label == "teddy bear" and conf == pytest.approx(0.87)
    assert bbox == {"x_min": 0.1562, "y_min": 0.1042,
                    "x_max": 0.4688, "y_max": 0.9375}


def test_parse_yolo_onnx_v8_output_with_nms():
    out = np.zeros((1, 84, 8400), dtype=np.float32)
    # Two overlapping "person" boxes (class 0): NMS keeps the stronger.
    for idx, (cx, conf) in enumerate([(320, 0.9), (325, 0.8)]):
        out[0, 0, idx] = cx
        out[0, 1, idx] = 320
        out[0, 2, idx] = 100
        out[0, 3, idx] = 200
        out[0, 4, idx] = conf
    dets = parse_yolo_onnx_output(
        out, scale=1.0, pad_x=0, pad_y=0, orig_width=640, orig_height=640,
        confidence_threshold=0.25)
    assert len(dets) == 1
    assert dets[0][0] == "person" and dets[0][1] == pytest.approx(0.9)


def test_parse_yolo_onnx_rejects_unknown_shape():
    with pytest.raises(perception_service.PerceptionUnavailable):
        parse_yolo_onnx_output(
            np.zeros((1, 5, 5)), scale=1.0, pad_x=0, pad_y=0,
            orig_width=100, orig_height=100, confidence_threshold=0.25)


async def test_graceful_skip_when_one_kind_unavailable(
    client, auth_headers, test_project, test_media, monkeypatch
):
    """OCR unavailable + object detection injected -> run succeeds, OCR noted."""
    from pathlib import Path

    path = Path(get_storage_service().get_path(test_media.storage_key))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fake")

    class FakeDetector:
        model_name = "fake-yolo"

        def detect(self, frames):
            return [Detection(label="teddy bear", confidence=0.9,
                              start_time=0.0, end_time=2.0,
                              model_name=self.model_name)]

    service = PerceptionService(
        object_detector=FakeDetector(),
        frame_sampler=lambda p, **kw: [SampledFrame(0.0, "f.jpg")],
    )
    monkeypatch.setattr(settings, "PERCEPTION_LABEL_MAP", "teddy bear=Monto")
    monkeypatch.setattr(settings, "TRANSCRIPTION_ENABLED", False)
    app.dependency_overrides[get_perception_service] = lambda: service
    try:
        resp = await client.post(
            f"/api/v1/projects/{test_project.id}/perception/run",
            json={"media_asset_id": str(test_media.id),
                  "kinds": ["object_detection", "ocr_text"]},
            headers=auth_headers)
    finally:
        app.dependency_overrides.pop(get_perception_service, None)
    assert resp.status_code == 200, resp.text
    run = resp.json()["runs"][0]
    assert run["events_created"]["object_detection"] == 1
    assert run["events_created"]["ocr_text"] == 0
    assert any("ocr_text skip hua" in n for n in run["notes"])


async def test_perception_status_endpoint(client, auth_headers):
    resp = await client.get("/api/v1/perception/status", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["enabled"] is True
    assert "yolo" in body and "ocr" in body and "label_map" in body


# ---------------------------------------------------------------------------
# (3) YOLO custom class label mapping
# ---------------------------------------------------------------------------

def test_label_map_parsing_and_apply(monkeypatch):
    monkeypatch.setattr(
        settings, "PERCEPTION_LABEL_MAP", "teddy bear=Monto, person = Anchor ,bad")
    assert settings.perception_label_map == {
        "teddy bear": "Monto", "person": "Anchor"}
    dets = apply_label_map([
        Detection(label="Teddy Bear", confidence=0.9),
        Detection(label="dog", confidence=0.8),
    ])
    assert dets[0].label == "Monto"
    assert dets[0].original_label == "Teddy Bear"
    assert dets[1].label == "dog" and dets[1].original_label is None


# ---------------------------------------------------------------------------
# (4) Synthesized music beds
# ---------------------------------------------------------------------------

def test_synthesize_music_bed_wav_is_real_audio():
    data = synthesize_music_bed_wav("happy", 4.0)
    with wave.open(io.BytesIO(data)) as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 44100
        frames = wav.readframes(wav.getnframes())
    samples = np.frombuffer(frames, dtype="<i2")
    assert len(samples) == pytest.approx(4 * 44100, abs=4410)
    assert np.max(np.abs(samples)) > 1000  # audible, not silence
    beds = list_music_beds()
    assert beds and all(b["synthesized"] and b["royalty_free"] for b in beds)
    assert {b["mood"] for b in beds} >= {"happy", "kids", "emotional"}


async def _asset(db, project, name, media_type=MediaType.VIDEO, duration=12.0):
    asset = MediaAsset(
        id=uuid.uuid4(), project_id=project.id, original_filename=name,
        storage_key=f"media/{uuid.uuid4()}-{name}",
        media_type=media_type,
        mime_type="video/mp4" if media_type == MediaType.VIDEO else "image/jpeg",
        file_size=1000, checksum="x" * 64, duration=duration,
        width=1080, height=1920, fps=30,
        audio_codec="aac" if media_type == MediaType.VIDEO else None,
        status=MediaStatus.READY)
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


async def test_auto_editor_music_request_gets_synthesized_bed(
    client, auth_headers, db_session, test_project
):
    clip = await _asset(db_session, test_project, "jungle.mp4")
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "10 second vertical, khush wala, music lagao",
              "media_asset_ids": [str(clip.id)], "render": "none"})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["music"]["source"] == "synthesized_bed"
    assert data["music"]["synthesized"] is True
    assert any("synthesized music bed" in e for e in data["explanations"])
    audio_tracks = [t for t in data["timeline"]["tracks"] if t["type"] == "audio"]
    music_clips = [c for t in audio_tracks for c in t["clips"]
                   if c["properties"].get("role") == "background_music"]
    assert len(music_clips) == 1
    assert music_clips[0]["properties"]["synthesized"] is True
    # Bed is a real project asset (render compiler can resolve it).
    bed_id = music_clips[0]["source"]["media_asset_id"]
    bed = await db_session.get(MediaAsset, uuid.UUID(bed_id))
    assert bed is not None and bed.media_type == MediaType.AUDIO
    assert "synthesized" in bed.original_filename


# ---------------------------------------------------------------------------
# (1) Content-aware storyline (LLM off) + missing guidance + LLM/HF UX
# ---------------------------------------------------------------------------

async def test_content_aware_hook_and_missing_guidance(
    client, auth_headers, db_session, test_project
):
    plain = await _asset(db_session, test_project, "clip-a.mp4")
    rich = await _asset(db_session, test_project, "clip-b.mp4")
    # Rich evidence only on the second clip: Monto (mapped) + dialogue.
    db_session.add_all([
        PerceptionEvent(
            project_id=test_project.id, media_asset_id=rich.id,
            kind="object_detection", label="Monto", confidence=0.87,
            bbox={"x_min": 0.2, "y_min": 0.1, "x_max": 0.8, "y_max": 0.9,
                  "original_label": "teddy bear"},
            start_time=0.0, end_time=4.0, source="yolo",
            model_name="yolov8n.onnx"),
        PerceptionEvent(
            project_id=test_project.id, media_asset_id=rich.id,
            kind="transcript", label="dialogue",
            text="Monto jungle me gaya", confidence=0.9,
            start_time=0.0, end_time=3.0, source="whisper",
            model_name="faster-whisper"),
    ])
    await db_session.commit()
    resp = await client.post(
        f"/api/v1/projects/{test_project.id}/auto-editor",
        headers=auth_headers,
        json={"instruction": "Monto jungle me jaye, phir hiran se mile, "
                             "12 second vertical",
              "media_asset_ids": [str(plain.id), str(rich.id)],
              "render": "none"})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["mode"] == "deterministic_parser"  # LLM off, still aware
    assert data["content_awareness"]["mode"] == "content_aware"
    assert "Monto" in data["content_awareness"]["objects_seen"]
    clips = data["timeline"]["tracks"][0]["clips"]
    # Hook is the evidence-rich clip, not merely the first upload.
    assert clips[0]["source"]["media_asset_id"] == str(rich.id)
    assert clips[0]["properties"]["role"] == "hook"
    assert "perception: Monto" in data["explanations"][0] or \
        any("perception: Monto" in e for e in data["explanations"])
    # hiran unverified -> guidance, including label-map suggestion.
    missing = {m["requested"]: m for m in data["missing_requests"]}
    assert "hiran" in missing
    assert "3-5 second" in missing["hiran"]["guidance"]
    assert "PERCEPTION_LABEL_MAP" in missing["hiran"]["guidance"]
    # LLM/HF config UX: missing vars named, no secrets echoed.
    assert data["llm"]["configured"] is False
    assert "LLM_API_URL" in data["llm"]["missing"]
    assert data["hf_model"]["token_present"] is False


async def test_hf_planner_mocked_and_fallback(monkeypatch):
    asset_id = str(uuid.uuid4())
    monkeypatch.setattr(settings, "HF_MODEL_ID", "Julmi45/AIVideoDirector-Model")
    monkeypatch.setattr(settings, "HF_API_TOKEN", "test-token-not-real")

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content":
                    '{"clips":[{"media_asset_id":"' + asset_id +
                    '","duration_seconds":3,"role":"hook"}]}'}}]}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            assert headers["Authorization"].startswith("Bearer ")
            assert json["model"] == "Julmi45/AIVideoDirector-Model"
            return FakeResponse()

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    plan = await auto_editor_service._hf_plan("prompt", {asset_id})
    assert plan is not None and plan["clips"][0]["media_asset_id"] == asset_id

    # Hallucinated asset from HF -> rejected -> deterministic fallback.
    plan_bad = await auto_editor_service._hf_plan("prompt", {str(uuid.uuid4())})
    assert plan_bad is None

    # Unconfigured -> None (no call attempted).
    monkeypatch.setattr(settings, "HF_API_TOKEN", None)
    assert await auto_editor_service._hf_plan("prompt", {asset_id}) is None
    status = settings.hf_config_status()
    assert status["configured"] is False and "HF_API_TOKEN" in status["hint"]
