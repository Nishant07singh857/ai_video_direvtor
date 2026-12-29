"""Phase 4 (Team C): external-systems honesty tests.

Every system here is exercised at its real boundary, with no fabricated
success:

* LLM -- a real local HTTP server speaking the OpenAI-compatible
  chat-completions shape drives ``swarm_orchestrator.call_llm`` over a
  socket; the returned story draft then goes through the real grounding
  validation (``story_generator.validate_llm_story``).  This proves the
  transport + validation contract, NOT that any real provider/model
  produces good stories (no provider is contacted).
* S3 -- botocore's Stubber intercepts the real boto3 client at the API
  boundary and asserts bucket/key parameters.  This proves request
  shaping and error mapping, NOT live AWS/MinIO behaviour.
* Redis/Celery -- queue topology, task registration, routing and eager
  dispatch of a real task; Redis itself is pointed at a closed port and
  must fail honestly (no Redis server is assumed or faked).
* docker-compose.prod.yml -- parsed as YAML and checked against the
  code's queue topology / required-env contract.  Docker is not run.
* GPU -- the real FFmpeg encoder probe, cross-checked against
  ``ffmpeg -encoders``; compiled-in hardware encoders must not be
  reported usable/recommended unless the runtime 1-frame test passes,
  and the CPU ``libx264`` fallback must always be named.
* Whisper -- opt-in gating only.  No model is downloaded: disabled
  paths must return honest ``unavailable`` results, and the injected
  transcriber seam of the perception service is exercised as a seam
  (its output is labelled as coming from that seam's contract, and
  garbage segments are filtered, never invented).
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import socket
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.core.config import settings

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# LLM: local OpenAI-compatible stub server over a real socket
# ---------------------------------------------------------------------------

class _StubLLM:
    """Minimal OpenAI-compatible chat-completions server on 127.0.0.1."""

    def __init__(self):
        self.requests: list[dict] = []
        self.responses: list[tuple[int, dict]] = []  # (status, json body)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server API
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                outer.requests.append({
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "body": json.loads(raw.decode("utf-8")),
                })
                status, payload = outer.responses.pop(0) if outer.responses else (
                    500, {"error": "no stub response queued"})
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):  # keep test output clean
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/v1/chat/completions"

    def queue_content(self, content: str, status: int = 200):
        self.responses.append((status, {
            "choices": [{"message": {"role": "assistant", "content": content}}],
        }))

    def close(self):
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def stub_llm(monkeypatch):
    # Isolate from ambient proxy env: httpx builds proxy mounts from the
    # environment and a malformed NO_PROXY entry crashes AsyncClient()
    # construction before any request.  The stub is on 127.0.0.1 and must
    # be reached directly.
    for var in ("http_proxy", "https_proxy", "all_proxy",
                "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    stub = _StubLLM()
    monkeypatch.setattr(settings, "LLM_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_API_URL", stub.url)
    monkeypatch.setattr(settings, "LLM_MODEL", "stub-model-1")
    monkeypatch.setattr(settings, "LLM_API_KEY", "test-key-not-real")
    monkeypatch.setattr(settings, "LLM_TIMEOUT_SECONDS", 5.0)
    yield stub
    stub.close()


async def test_llm_call_llm_real_http_roundtrip_and_request_shape(stub_llm):
    from app.services.swarm_orchestrator import call_llm

    stub_llm.queue_content(json.dumps({"keywords": ["dog"], "emotions": ["calm"]}))
    result = await call_llm("suggest keywords", retries=1)

    assert result == {"keywords": ["dog"], "emotions": ["calm"]}
    assert len(stub_llm.requests) == 1
    req = stub_llm.requests[0]
    assert req["path"] == "/v1/chat/completions"
    assert req["authorization"] == "Bearer test-key-not-real"
    assert req["body"]["model"] == "stub-model-1"
    assert req["body"]["messages"] == [{"role": "user", "content": "suggest keywords"}]
    assert req["body"]["response_format"] == {"type": "json_object"}


async def test_llm_disabled_or_unconfigured_never_touches_network(stub_llm, monkeypatch):
    from app.services.swarm_orchestrator import call_llm
    from app.services.story_generator import llm_configured

    assert llm_configured() is True
    monkeypatch.setattr(settings, "LLM_ENABLED", False)
    assert llm_configured() is False
    with pytest.raises(RuntimeError, match="LLM is not configured"):
        await call_llm("hello", retries=1)

    monkeypatch.setattr(settings, "LLM_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_MODEL", "")
    assert llm_configured() is False
    with pytest.raises(RuntimeError, match="LLM is not configured"):
        await call_llm("hello", retries=1)

    assert stub_llm.requests == []  # no HTTP was attempted in either case


async def test_llm_http_error_and_invalid_json_fail_visibly(stub_llm):
    from app.services.swarm_orchestrator import call_llm

    stub_llm.queue_content("upstream exploded", status=500)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        await call_llm("hello", retries=1)

    stub_llm.queue_content("this is not json at all")
    with pytest.raises(RuntimeError, match="LLM provider failed"):
        await call_llm("hello", retries=1)


async def test_llm_prose_wrapped_json_is_extracted_not_invented(stub_llm):
    from app.services.swarm_orchestrator import call_llm

    stub_llm.queue_content('Here is the result: {"narrative_arc": "rising"} hope it helps')
    assert await call_llm("hello", retries=1) == {"narrative_arc": "rising"}


def _grounded_evidence():
    shot_a = SimpleNamespace(id=uuid.uuid4(), start_time=0.0, end_time=4.0)
    shot_b = SimpleNamespace(id=uuid.uuid4(), start_time=4.0, end_time=9.5)
    events = [
        {"label": "dog", "text": None, "start_time": 0.0, "end_time": 4.0},
        {"label": None, "text": "welcome home", "start_time": 4.0, "end_time": 9.5},
    ]
    return [shot_a, shot_b], events


def _story_payload(shots, **overrides):
    payload = {
        "title": "The dog comes home",
        "description": "A dog is welcomed home.",
        "themes": ["dog"],
        "entities": ["dog"],
        "acts": [{
            "title": "Arrival",
            "narration": "The dog arrives and is welcomed home.",
            "shot_ids": [str(shots[0].id), str(shots[1].id)],
            "timestamps": [0.0, 9.5],
            "entities": ["dog"],
        }],
    }
    payload.update(overrides)
    return payload


async def test_llm_story_draft_validated_against_grounded_evidence(stub_llm):
    """Stub-LLM draft -> real validate_llm_story: grounded draft passes."""
    from app.services.story_generator import validate_llm_story
    from app.services.swarm_orchestrator import call_llm

    shots, events = _grounded_evidence()
    stub_llm.queue_content(json.dumps(_story_payload(shots)))
    payload = await call_llm("write the story", retries=1)

    validated, errors = validate_llm_story(payload, events, shots)
    assert errors == []
    assert validated is not None
    assert validated["title"] == "The dog comes home"
    assert validated["acts"][0]["shot_ids"] == [str(s.id) for s in shots]
    assert validated["acts"][0]["timestamps"] == [0.0, 9.5]
    assert validated["entities"] == ["dog"]


@pytest.mark.parametrize("mutate,error_prefix", [
    (lambda p, s: p["acts"][0].update(shot_ids=[str(uuid.uuid4())]),
     "hallucinated_shot_id:"),
    (lambda p, s: p["acts"][0].update(timestamps=[123.0]),
     "hallucinated_timestamp:"),
    (lambda p, s: p["acts"][0].update(entities=["spaceship"]),
     "hallucinated_entity:spaceship"),
    (lambda p, s: p.update(themes=["underwater city"]),
     "hallucinated_theme:underwater city"),
    (lambda p, s: p.update(acts=[]), "missing_acts"),
])
async def test_llm_story_hallucinations_rejected(stub_llm, mutate, error_prefix):
    """Any ungrounded reference rejects the whole draft (fallback path)."""
    from app.services.story_generator import validate_llm_story
    from app.services.swarm_orchestrator import call_llm

    shots, events = _grounded_evidence()
    payload = _story_payload(shots)
    mutate(payload, shots)
    stub_llm.queue_content(json.dumps(payload))
    draft = await call_llm("write the story", retries=1)

    validated, errors = validate_llm_story(draft, events, shots)
    assert validated is None
    assert any(e.startswith(error_prefix) for e in errors), errors


async def test_swarm_story_agent_refuses_to_invent_clips(stub_llm):
    """LLM returns no valid clips + no CV shots -> visible error, no intro clip."""
    from app.services.swarm_orchestrator import AgentPipelineMessage, MasterStoryEditorAgent

    stub_llm.queue_content(json.dumps({"narrative_arc": "x", "selected_clips": [
        {"start": 5, "end": 5}, {"start": "soon", "end": 9}, "junk",
    ]}))
    message = AgentPipelineMessage(
        project_id="p1", timeline_state={}, metadata={"visual_analysis": {"shots": []}})
    with pytest.raises(RuntimeError, match="swarm_no_clips"):
        await MasterStoryEditorAgent().process(message)


async def test_swarm_story_agent_accepts_valid_llm_clips(stub_llm):
    from app.services.swarm_orchestrator import AgentPipelineMessage, MasterStoryEditorAgent

    stub_llm.queue_content(json.dumps({
        "narrative_arc": "rising",
        "selected_clips": [{"start": 1.5, "end": 4.0, "reason": "hook"}],
    }))
    message = AgentPipelineMessage(
        project_id="p1", timeline_state={}, metadata={"visual_analysis": {"shots": []}})
    result = await MasterStoryEditorAgent().process(message)
    assert result.metadata["selected_clips"] == [
        {"start": 1.5, "end": 4.0, "reason": "hook"}]
    assert result.metadata["narrative_arc"] == "rising"


# ---------------------------------------------------------------------------
# S3: botocore Stubber at the real boto3 boundary (no live bucket)
# ---------------------------------------------------------------------------

@pytest.fixture
def s3_service(monkeypatch):
    pytest.importorskip("boto3")
    monkeypatch.setattr(settings, "S3_BUCKET", "phase4-test-bucket")
    monkeypatch.setattr(settings, "S3_ACCESS_KEY", "test-access-key")
    monkeypatch.setattr(settings, "S3_SECRET_KEY", "test-secret-key")
    monkeypatch.setattr(settings, "S3_REGION", "us-east-1")
    monkeypatch.setattr(settings, "S3_ENDPOINT", None)
    from app.services.storage.s3_storage import S3StorageService
    return S3StorageService()


def test_s3_save_open_exists_delete_via_stubber(s3_service):
    from botocore.response import StreamingBody
    from botocore.stub import ANY, Stubber

    svc = s3_service
    assert svc.bucket_name == "phase4-test-bucket"
    with Stubber(svc.s3_client) as stub:
        stub.add_response("put_object", {}, {
            "Bucket": "phase4-test-bucket", "Key": "media/clip.mp4",
            "Body": ANY, "ChecksumAlgorithm": ANY,
        })
        assert svc.save("media/clip.mp4", io.BytesIO(b"fake-video-bytes")) == "media/clip.mp4"

        # download_fileobj heads the object first (transfer sizing).
        stub.add_response("head_object", {"ContentLength": 16},
                          {"Bucket": "phase4-test-bucket", "Key": "media/clip.mp4"})
        stub.add_response("get_object", {
            "Body": StreamingBody(io.BytesIO(b"fake-video-bytes"), 16),
        }, {"Bucket": "phase4-test-bucket", "Key": "media/clip.mp4"})
        assert svc.open("media/clip.mp4").read() == b"fake-video-bytes"

        stub.add_response("head_object", {},
                          {"Bucket": "phase4-test-bucket", "Key": "media/clip.mp4"})
        assert svc.exists("media/clip.mp4") is True

        # delete() = exists() head + delete_object, in that order.
        stub.add_response("head_object", {},
                          {"Bucket": "phase4-test-bucket", "Key": "media/clip.mp4"})
        stub.add_response("delete_object", {},
                          {"Bucket": "phase4-test-bucket", "Key": "media/clip.mp4"})
        assert svc.delete("media/clip.mp4") is True
        stub.assert_no_pending_responses()


def test_s3_missing_key_maps_to_none_false_and_no_delete(s3_service):
    from botocore.stub import Stubber

    svc = s3_service
    with Stubber(svc.s3_client) as stub:
        # open() -> download_fileobj heads first; a 404 head is the
        # missing-key signal the service maps to None.
        stub.add_client_error("head_object", http_status_code=404,
                              service_error_code="404")
        assert svc.open("missing.mp4") is None

        stub.add_client_error("head_object", http_status_code=404,
                              service_error_code="404")
        assert svc.exists("missing.mp4") is False

        # delete of a missing key short-circuits: only the head is queued,
        # so any delete_object call would fail the stubber.
        stub.add_client_error("head_object", http_status_code=404,
                              service_error_code="NotFound")
        assert svc.delete("missing.mp4") is False
        stub.assert_no_pending_responses()


def test_s3_permission_error_is_not_swallowed_as_missing(s3_service):
    from botocore.exceptions import ClientError
    from botocore.stub import Stubber

    svc = s3_service
    with Stubber(svc.s3_client) as stub:
        stub.add_client_error("head_object", http_status_code=403,
                              service_error_code="AccessDenied")
        with pytest.raises(ClientError):
            svc.exists("media/clip.mp4")
        stub.add_client_error("head_object", http_status_code=403,
                              service_error_code="AccessDenied")
        with pytest.raises(ClientError):
            svc.open("media/clip.mp4")


def test_s3_presigned_url_is_real_local_signing(s3_service):
    url = s3_service.get_url("media/clip.mp4", expires_in=600)
    parsed = urlparse(url)
    assert "phase4-test-bucket" in parsed.netloc
    assert parsed.path.endswith("/media/clip.mp4")
    query = parse_qs(parsed.query)
    # SigV4 (X-Amz-Expires=600) or legacy SigV2 (Expires=<epoch>) depending
    # on client config; either way the URL is signed locally with a real
    # expiry ~600s out and no network call.
    import time
    if "X-Amz-Expires" in query:
        assert query["X-Amz-Expires"] == ["600"]
        assert query.get("X-Amz-Signature")
    else:
        assert abs(int(query["Expires"][0]) - (time.time() + 600)) < 60
        assert query.get("Signature")


def test_storage_factory_honours_provider_env(monkeypatch):
    pytest.importorskip("boto3")
    from app.services import storage

    monkeypatch.setattr(storage, "_storage_manager", None)
    monkeypatch.setattr(settings, "STORAGE_PROVIDER", "local")
    assert isinstance(storage.get_storage_service(), storage.LocalStorageService)

    monkeypatch.setattr(settings, "STORAGE_PROVIDER", "s3")
    monkeypatch.setattr(settings, "S3_BUCKET", "phase4-test-bucket")
    monkeypatch.setattr(settings, "S3_ACCESS_KEY", "test-access-key")
    monkeypatch.setattr(settings, "S3_SECRET_KEY", "test-secret-key")
    # S3 is not supported end-to-end (get_path call sites): the factory
    # fails fast instead of returning a backend that 500s per request,
    # even with bucket/keys configured.
    with pytest.raises(RuntimeError, match="not supported"):
        storage.get_storage_service()


# ---------------------------------------------------------------------------
# Redis / Celery: config, registration, routing, eager dispatch, honest failure
# ---------------------------------------------------------------------------

def test_celery_topology_registration_and_routing():
    from app.workers import WORKER_QUEUE_TOPOLOGY, celery_app

    celery_app.loader.import_default_modules()  # the include=[...] modules
    assert celery_app.conf.broker_url == settings.REDIS_URL
    assert celery_app.conf.result_backend == settings.REDIS_URL
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.accept_content == ["json"]
    assert celery_app.conf.task_default_queue == "maintenance"
    assert celery_app.conf.task_always_eager is False  # eager is test-only

    for queue, cfg in WORKER_QUEUE_TOPOLOGY.items():
        assert cfg["tasks"], queue
        for task_name in cfg["tasks"]:
            assert task_name in celery_app.tasks, f"{task_name} not registered"
            assert celery_app.conf.task_routes[task_name] == {"queue": queue}


def test_celery_eager_dispatch_runs_real_task_body():
    from app.workers import celery_app
    from app.workers.render_tasks import retry_failed_renders

    celery_app.loader.import_default_modules()
    celery_app.conf.task_always_eager = True
    celery_app.conf.task_eager_propagates = True
    try:
        result = retry_failed_renders.delay(0)
    finally:
        celery_app.conf.task_always_eager = False
        celery_app.conf.task_eager_propagates = False
    assert result.state == "SUCCESS"
    # The task honestly reports that automatic retries are disabled
    # instead of pretending it retried anything.
    assert result.get() == {
        "retried_jobs": 0,
        "reason": "automatic retries disabled; retry a job explicitly",
    }


async def test_redis_client_config_and_honest_connection_failure(monkeypatch):
    """No Redis server is faked: a closed port must raise, quickly."""
    import redis.asyncio as redis_asyncio
    from redis.exceptions import ConnectionError as RedisConnectionError

    from app.core import redis as redis_module

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    closed_port = sock.getsockname()[1]
    sock.close()

    monkeypatch.setattr(settings, "REDIS_URL", f"redis://127.0.0.1:{closed_port}/0")
    monkeypatch.setattr(redis_module, "_redis_client", None)
    client = await redis_module.get_redis()
    assert isinstance(client, redis_asyncio.Redis)
    kwargs = client.connection_pool.connection_kwargs
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == closed_port
    assert kwargs["decode_responses"] is True
    assert kwargs["socket_connect_timeout"] == 0.35
    assert kwargs["socket_timeout"] == 0.5

    with pytest.raises(RedisConnectionError):
        await client.ping()

    await redis_module.close_redis()
    assert redis_module._redis_client is None


# ---------------------------------------------------------------------------
# docker-compose.prod.yml: static contract validation (Docker not run)
# ---------------------------------------------------------------------------

def _compose():
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load((REPO_ROOT / "docker-compose.prod.yml").read_text())


def _env_dict(service: dict) -> dict[str, str]:
    env = {}
    for item in service.get("environment") or []:
        key, _, value = str(item).partition("=")
        env[key] = value
    return env


def test_compose_services_queues_and_shared_volumes():
    from app.workers import WORKER_QUEUE_TOPOLOGY

    compose = _compose()
    services = compose["services"]
    assert set(services) == {
        "api", "worker-render", "worker-ai", "worker-maintenance", "migrate",
        "frontend", "db", "redis",
    }

    # Every queue the code routes to is consumed by some worker service.
    consumed: set[str] = set()
    for name in ("worker-render", "worker-ai", "worker-maintenance"):
        command = services[name]["command"]
        assert "celery -A app.workers:celery_app worker" in command
        queues = command.split("--queues=", 1)[1].split()[0]
        consumed.update(queues.split(","))
    assert set(WORKER_QUEUE_TOPOLOGY) <= consumed

    # Shared media volume across api + all workers; backups only in api.
    for name in ("api", "worker-render", "worker-ai", "worker-maintenance"):
        volumes = [str(v) for v in services[name].get("volumes") or []]
        assert any(v.startswith("media_data:") for v in volumes), name
    assert any(str(v).startswith("backups_data:")
               for v in services["api"].get("volumes") or [])
    for name in ("worker-render", "worker-ai", "worker-maintenance"):
        assert not any(str(v).startswith("backups_data:")
                       for v in services[name].get("volumes") or []), name

    assert set(compose["volumes"]) >= {
        "postgres_data", "media_data", "backups_data", "hf_cache"}
    assert services["db"]["image"].startswith("pgvector/pgvector:")
    assert services["redis"]["image"].startswith("redis:")


def test_compose_required_env_and_production_honesty():
    services = _compose()["services"]
    for name in ("api", "worker-render", "worker-ai", "worker-maintenance"):
        env = _env_dict(services[name])
        assert env["ENVIRONMENT"] == "production"
        assert env["DEBUG"] == "false"
        assert env["CELERY_ENABLED"] == "true"
        assert env["RENDER_SYNC_FALLBACK"] == "false"
        # Secrets/URLs must be operator-supplied (:? = fail if unset),
        # never baked-in defaults.
        for key in ("SECRET_KEY", "DATABASE_URL", "DATABASE_URL_SYNC", "REDIS_URL"):
            assert ":?" in env[key], f"{name}.{key} must be required, got {env[key]!r}"
        assert "postgres:postgres" not in env["DATABASE_URL"]

    api_env = _env_dict(services["api"])
    assert ":?" in api_env["BACKEND_CORS_ORIGINS"]
    # Production compose defaults transcription OFF, matching the app and
    # .env.example defaults (operator can explicitly opt in; enabling
    # downloads the faster-whisper model into the persistent HF cache
    # volume) -- assert it stays explicit rather than silently flipping.
    assert api_env["TRANSCRIPTION_ENABLED"] == "${TRANSCRIPTION_ENABLED:-false}"
    assert api_env["HF_HOME"] == "/data/hf-cache"

    for name in ("db",):
        env = _env_dict(services[name])
        for key in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
            assert ":?" in env[key], f"{name}.{key} must be required"

    # Referenced Dockerfiles actually exist in the repo.
    for name in ("api", "frontend"):
        dockerfile = services[name]["build"]["dockerfile"]
        assert (REPO_ROOT / dockerfile).is_file(), dockerfile


# ---------------------------------------------------------------------------
# GPU: real FFmpeg probe, compiled != usable, honest CPU fallback
# ---------------------------------------------------------------------------

def test_gpu_probe_matches_ffmpeg_and_never_overclaims():
    from app.api.rendering import _probe_ffmpeg_encoders

    ffmpeg = shutil.which(settings.FFMPEG_PATH or "ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed; probe covered by missing-ffmpeg test")

    caps = _probe_ffmpeg_encoders()
    assert caps["ffmpeg_available"] is True
    assert caps["fallback_encoder"] == "libx264"

    encoders = subprocess.run(
        [ffmpeg, "-hide_banner", "-encoders"],
        capture_output=True, text=True, timeout=10).stdout
    codec_map = {"nvenc": "h264_nvenc", "qsv": "h264_qsv",
                 "amf": "h264_amf", "videotoolbox": "h264_videotoolbox"}
    for name, codec in codec_map.items():
        # Compiled-in reporting matches the binary exactly...
        assert caps["compiled_encoders"][name] is (codec in encoders), name
        # ...and usable can never exceed compiled (runtime test gates it).
        if caps["hardware_encoders"][name]:
            assert caps["compiled_encoders"][name] is True

    recommended = caps["recommended_hwaccel"]
    if recommended is None:
        assert not any(caps["hardware_encoders"].values())
    else:
        assert caps["hardware_encoders"][recommended] is True


def test_gpu_probe_missing_ffmpeg_reports_unavailable(monkeypatch):
    from app.api.rendering import _probe_ffmpeg_encoders

    monkeypatch.setattr(settings, "FFMPEG_PATH", "/nonexistent/ffmpeg-phase4")
    _probe_ffmpeg_encoders.cache_clear()
    try:
        caps = _probe_ffmpeg_encoders()
    finally:
        _probe_ffmpeg_encoders.cache_clear()
    assert caps == {
        "ffmpeg_available": False,
        "compiled_encoders": {"nvenc": False, "qsv": False,
                              "amf": False, "videotoolbox": False},
        "hardware_encoders": {"nvenc": False, "qsv": False,
                              "amf": False, "videotoolbox": False},
        "recommended_hwaccel": None,
        "fallback_encoder": "libx264",
    }


# ---------------------------------------------------------------------------
# Whisper: opt-in gating, honest unavailable, injected seam (no download)
# ---------------------------------------------------------------------------

async def test_whisper_transcribe_video_disabled_is_unavailable_not_fake(monkeypatch):
    from video_engine.audio.speech import transcribe_video

    monkeypatch.setenv("TRANSCRIPTION_ENABLED", "false")
    # Even a nonexistent input reports the opt-in gate first: no ffmpeg
    # run, no model download, no invented segments.
    result = await transcribe_video(video_path="/nonexistent/clip.mp4")
    assert result["status"] == "unavailable"
    assert result["segments"] == []
    assert "TRANSCRIPTION_ENABLED" in result["error"]


async def test_whisper_faster_whisper_analyzer_gated_off_by_default(monkeypatch):
    from video_engine.audio.speech import (
        FasterWhisperSpeechAnalyzer,
        SpeechRecognitionStatus,
    )

    monkeypatch.setenv("TRANSCRIPTION_ENABLED", "false")
    analyzer = FasterWhisperSpeechAnalyzer()
    # faster-whisper may be installed; availability still requires opt-in
    # (or a local model directory), so nothing downloads implicitly.
    assert analyzer.is_available is False
    result = await analyzer.transcribe("/nonexistent/audio.wav")
    assert result.status is SpeechRecognitionStatus.UNAVAILABLE
    assert result.segments == []


async def test_whisper_disabled_reason_names_the_opt_in_gate(monkeypatch):
    from video_engine.audio.speech import FasterWhisperSpeechAnalyzer

    monkeypatch.setenv("TRANSCRIPTION_ENABLED", "false")
    result = await FasterWhisperSpeechAnalyzer().transcribe("/nonexistent/audio.wav")
    assert "TRANSCRIPTION_ENABLED" in (result.error_message or "")


async def test_whisper_get_speech_analyzer_unavailable_when_disabled(monkeypatch):
    from video_engine.audio import speech

    monkeypatch.setenv("TRANSCRIPTION_ENABLED", "false")
    monkeypatch.setattr(speech, "_speech_analyzer", None)
    analyzer = speech.get_speech_analyzer()
    assert analyzer.is_available is False
    result = await analyzer.transcribe("/nonexistent/audio.wav")
    assert result.segments == []
    assert "TRANSCRIPTION_ENABLED" in (result.error_message or "")


async def test_perception_transcribe_disabled_returns_honest_skip_note(
        db_session, test_media, monkeypatch):
    from app.services.perception_service import PerceptionService

    monkeypatch.setattr(settings, "TRANSCRIPTION_ENABLED", False)
    service = PerceptionService()
    detections, note = await service._transcribe(db_session, test_media, "/nonexistent.mp4")
    assert detections is None
    assert note is not None and "TRANSCRIPTION_ENABLED=false" in note


async def test_perception_transcribe_enabled_but_unavailable_raises(monkeypatch):
    """Settings on + env gate off (no model): honest PerceptionUnavailable.

    Also pins the current split: perception reads
    ``settings.TRANSCRIPTION_ENABLED`` while ``transcribe_video`` reads
    the ``TRANSCRIPTION_ENABLED`` env var directly, so both must agree
    for transcription to run -- and disagreement fails visibly rather
    than fabricating a transcript.
    """
    from app.services.perception_service import PerceptionService, PerceptionUnavailable

    monkeypatch.setattr(settings, "TRANSCRIPTION_ENABLED", True)
    monkeypatch.setenv("TRANSCRIPTION_ENABLED", "false")
    service = PerceptionService()
    with pytest.raises(PerceptionUnavailable, match="TRANSCRIPTION_ENABLED"):
        await service._transcribe(None, SimpleNamespace(id=uuid.uuid4()),
                                  "/nonexistent.mp4")


async def test_perception_injected_transcriber_seam_filters_garbage():
    """Injected seam: real segments pass through, garbage is dropped."""
    from app.services.perception_service import PerceptionService

    def fake_transcriber(path):
        assert path == "/media/clip.mp4"
        return [
            {"start": 0.0, "end": 1.5, "text": "hello world", "confidence": -0.2},
            {"start_time": 1.5, "end_time": 3.0, "text": "  second line  "},
            {"start": "soon", "end": 4.0, "text": "bad timestamps"},
            {"start": 4.0, "end": 3.0, "text": "backwards"},
            {"start": 5.0, "end": 6.0, "text": "   "},
            "not-a-dict",
        ]

    service = PerceptionService(transcriber=fake_transcriber)
    detections, note = await service._transcribe(None, None, "/media/clip.mp4")
    assert note is None
    assert [(d.start_time, d.end_time, d.text) for d in detections] == [
        (0.0, 1.5, "hello world"),
        (1.5, 3.0, "second line"),
    ]
    assert all(d.model_name == "faster-whisper" for d in detections)


def test_transcription_defaults_off_in_settings_and_env_example():
    assert settings.TRANSCRIPTION_ENABLED is False  # conftest + app default
    env_example = (REPO_ROOT / ".env.example").read_text()
    assert "TRANSCRIPTION_ENABLED=false" in env_example
    # Guard against an accidental implicit-download default creeping in:
    # the speech module must keep reading the opt-in env gate.
    speech_src = (REPO_ROOT / "video_engine" / "audio" / "speech.py").read_text()
    assert "_transcription_enabled()" in speech_src


def test_no_model_download_triggered_by_imports():
    """Importing the speech/perception modules loads no Whisper model."""
    from video_engine.audio.speech import FasterWhisperSpeechAnalyzer

    analyzer = FasterWhisperSpeechAnalyzer()
    assert analyzer._model is None
    # asyncio import kept honest: transcribe paths above are async and
    # were awaited for real, not stubbed at the coroutine level.
    assert asyncio.iscoroutinefunction(analyzer.transcribe)
