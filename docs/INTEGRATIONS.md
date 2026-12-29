# External Integrations — Setup, Cost, Live Verification, Honest Limits

Everything in this product that depends on a system **outside this repo**
(LLM provider, S3 bucket, GPU, model downloads, Blender binary, Redis)
is **opt-in and off by default** unless stated. When an integration is
off/missing, the API returns an honest `501`/warning — it never fabricates
captions, detections, music, 3D characters, or provider output.

Check the live state of all of them in one call (authenticated):

```bash
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8000/api/v1/integrations/status
```

`status` values: `available` (configured + locally detectable — **not**
proof a live external call succeeds), `disabled`, `not_configured`,
`unavailable`, `not_supported`. The response never contains keys,
credentials, or connection URLs. Each section below says how to prove the
integration live, what it costs, and what the test suite does/does not
prove (mocks sit at the boundary and are labelled as such).

---

## LLM provider

- **What it powers:** LLM story writer / auto-editor planner / swarm
  routes. Without it, the deterministic parser + heuristic storyline run
  (labelled `deterministic_parser` in `/auto-editor/capabilities`).
- **Env:** `LLM_ENABLED=true`, `LLM_API_URL` (OpenAI-compatible
  chat-completions endpoint), `LLM_MODEL`, `LLM_API_KEY`,
  `LLM_TIMEOUT_SECONDS=60`. Prod compose forwards all `LLM_*`.
- **Cost:** billed by your provider per token/request; this repo bundles
  no model and no key. Check the provider's pricing page — quality and
  price vary wildly by model, and neither is proven by this repo.
- **Verify live:** set the env, restart, `GET /integrations/status`
  shows `llm: available`, then run one real storyline/auto-editor request
  and confirm the mode is `llm_planner`. LLM drafts are validated against
  grounded perception evidence; hallucinated shot ids/timestamps/entities
  are rejected with deterministic fallback.
- **Tests prove:** transport + validation against a local stub server
  (`backend/tests/test_phase4_external.py`). They do **not** prove any
  real provider's output quality, latency, or uptime.
- **Failure mode:** disabled/incomplete config → `501` on LLM-only routes;
  provider errors surface as errors, never invented text.

## Perception (YOLO + OCR + Whisper)

- **What it powers:** grounded storyline candidates citing real object
  detections, OCR text, and transcript dialogue; hook/climax roles by
  perception salience (content-aware, not just position).
- **Light route (recommended, no torch):**
  `pip install -r backend/requirements-perception.txt` (onnxruntime) +
  `python scripts/download_perception_model.py` — downloads a pinned
  YOLO ONNX export (yolov10n ~9.4MB default, yolov8n ~12.8MB) into
  `./models/`, SHA-256 verified, auto-discovered (or set
  `PERCEPTION_YOLO_ONNX_MODEL`). Community ONNX exports (official
  Ultralytics HF repos ship only `.pt`); live-proven 2026-12-23 and
  2026-12-27 on CPU. `--check` reports status without downloading.
- **Heavy route:** `PERCEPTION_YOLO_BACKEND=ultralytics` with
  ultralytics/torch installed (uncomment in
  `backend/requirements-perception.txt`); weights download on first
  explicit run.
- **Env:** `PERCEPTION_ENABLED=true` (default on, graceful skip when no
  route is ready; `false` forces off), `PERCEPTION_YOLO_BACKEND`
  (`auto|onnx|ultralytics`), `PERCEPTION_OCR_ENGINE`
  (`tesseract` default — also needs the tesseract binary + Hindi data;
  `paddleocr|easyocr` heavy), `PERCEPTION_SAMPLE_INTERVAL_SECONDS=2.0`,
  `PERCEPTION_CONFIDENCE_THRESHOLD=0.25`, `PERCEPTION_MAX_FRAMES=900`,
  optional `PERCEPTION_LABEL_MAP="teddy bear=Monto"` (declared rename,
  not custom training).
- **Captions / transcription (opt-in):**
  `python scripts/download_whisper_model.py` (default `small` ~244MB —
  the Hindi-usable size; `tiny`/`base` Hindi is garbled/Urdu-script),
  then set the printed `TRANSCRIPTION_ENABLED=true` +
  `TRANSCRIPTION_MODEL_SIZE=<model dir>` env and restart. Off by
  default; nothing downloads implicitly; no transcript -> captions are
  skipped with a warning, never invented.
- **Cost:** no per-call fee (open weights), but real compute: CPU time
  per run, disk for weights, egress for the one-time download.
- **Verify live:** `GET /projects/{id}/perception/status`, then
  `POST /projects/{id}/perception/run` on a real clip and check the
  summary events cite actual detections/OCR/transcript lines.
- **Known limits:** YOLO COCO classes are generic (`person`, `cat`,
  `teddy bear`, …) — it will not recognise a named character like
  "Monto" (label map only renames a whole class). A run is
  **synchronous** and capped at `PERCEPTION_MAX_FRAMES` sampled frames;
  long footage is sampled, not exhaustively scanned.
- **Failure mode:** disabled or no route ready → per-kind skip notes,
  honest `501` only when nothing requested can run; no fake
  detections/captions.

## S3 storage

- **What it powers:** `STORAGE_PROVIDER=s3` media storage instead of the
  local shared volume (the supported prod model today is local disk).
- **Env:** `STORAGE_PROVIDER=s3`, `S3_BUCKET`, `S3_ACCESS_KEY`,
  `S3_SECRET_KEY`, optional `S3_ENDPOINT` (MinIO/S3-compatible); or the
  `S3_BUCKET`/`S3_ACCESS_KEY`/`S3_SECRET_KEY`/`S3_REGION` (the old `AWS_*` aliases are removed; no default bucket). Prod compose forwards `S3_*`.
- **Cost:** your cloud bill — storage per GB-month plus request/egress
  fees. Use a least-privilege bucket policy; keys via secret manager.
- **Verify live:** point at a real (ideally throwaway) bucket, upload one
  asset, confirm the object exists in the bucket, play it back through
  the signed-URL endpoint, delete it and confirm removal.
- **Tests prove:** request shaping + error mapping via botocore's
  Stubber (mock at the AWS boundary). No live AWS/MinIO bucket is
  exercised in CI.
- **Failure mode:** incomplete config → `storage: not_configured` in the
  status endpoint; permission errors propagate, never silently swallowed.

## GPU / NVENC encoding

- **What it powers:** hardware H.264 encode (`nvenc`, `qsv`, `amf`,
  `videotoolbox`) instead of CPU `libx264`.
- **Env:** none. An encoder is reported usable only after a runtime
  1-frame FFmpeg probe passes on that machine
  (`GET /rendering/capabilities`, also in `/integrations/status`).
  A compiled-in encoder on a GPU-less host reports compiled-but-unusable.
- **Cost:** hardware you own, or cloud GPU instance hours. The prod
  image has no CUDA runtime; GPU hosts need host driver/device plumbing
  beyond `docker-compose.prod.yml`.
- **Verify live:** on the GPU host, `/integrations/status` shows
  `gpu_encoding: available` with your encoder listed, then run one real
  export and confirm the render log/encoder used. CI has no GPU, so no
  real NVENC encode is proven there — probe logic is contract-tested
  with the probe mocked at the boundary.
- **Failure mode:** no usable GPU → automatic CPU `libx264` fallback.
  Rendering never claims GPU speed it does not have.

## Blender (real 3D scene render)

- **What it powers:** `POST /projects/{id}/auto-editor/blender` — a real
  headless Blender scene render (animated 3D title scene).
- **Env:** install Blender yourself (free/open-source, not bundled);
  set `BLENDER_PATH=/absolute/path/to/blender` if it is not on `PATH`.
  Prod compose forwards `BLENDER_PATH`, but the prod image does not
  contain Blender — you must add it to the image/host yourself.
- **Cost:** free software; render time is your CPU/GPU. Complex scenes
  are slow on CPU — the built-in route renders a simple title scene.
- **Verify live:** `blender --version` on the host, status endpoint shows
  `blender: available`, then call the route on a project and check the
  rendered frames directory.
- **Failure mode:** absent/unexecutable → honest `501` with the reason;
  the 3D *effects* below keep working.

## 3D character generation

- **Status: `not_supported` — by design, stated plainly.** This product
  does **not** generate 3D characters or animated 3D scenes from a
  prompt. That requires an external text-to-video/3D model (GPU-heavy,
  provider-billed) which is not integrated.
- **What exists instead:** 3D *effects* on your real footage/photos —
  `parallax_3d`, `perspective_tilt`, `orbit_3d`, `cube_flip`,
  `page_turn`, `perspective_zoom`, `3d_text` — plus the optional Blender
  scene render above. Calling these "3D animation generation" would be
  a fake claim, so the UI/API label them effects.

## Music

- **Status:** user-upload only. Upload an audio file and the auto-editor
  lays it as a ducked background-music track under the voice.
- **Not included:** no bundled music library and no music generation —
  licensing/generation are external. If music is requested but no audio
  file is uploaded, the editor returns a warning and adds **no** fake
  music. Cost/rights of any track you upload are yours to clear.

## Redis / Celery (production)

- **What it powers:** render/AI queues (`render_gpu`, `ai_analysis`,
  `maintenance`), JWT revocation denylist.
- **Env (production, required):** `REDIS_PASSWORD` (strong, unique) and
  `REDIS_URL` embedding the **same** password, e.g.
  `redis://:<REDIS_PASSWORD>@redis:6379/0`. Prod compose runs Redis with
  `--requirepass $REDIS_PASSWORD`, AOF persistence (`redis_data` volume),
  `noeviction`, and does not publish the port. Startup rejects
  placeholder passwords in production. Local dev may use a passwordless
  `redis://localhost:6379/0` — never expose that beyond your machine:
  anyone with Redis access can inject Celery tasks
  (code-execution-equivalent).
- **Cost:** a small always-on instance/container; memory for queued
  tasks + 24 h results + denylist.
- **Verify live:** `GET /health/redis` and `GET /health/celery` return
  healthy; queue one render and watch it drain. CI pings a real Redis
  service; a full prod-stack boot remains an operator step.
- **Failure mode:** `CELERY_ENABLED=false` = local sync render fallback
  (`RENDER_SYNC_FALLBACK`, dev only). In production keep
  `RENDER_SYNC_FALLBACK=false` so a dead broker fails loudly (`503`)
  instead of rendering inside the API process.

---

## What is proven where (summary)

| Integration | Proven in tests/CI | Needs your live system to prove |
|---|---|---|
| LLM | stub-server transport + hallucination validation | provider quality/latency/billing |
| Perception/Whisper | gating `501`s, DI detector paths | real model run on your footage |
| S3 | botocore Stubber request/error mapping | bucket permissions, egress, cost |
| GPU/NVENC | probe logic (mocked boundary), CPU fallback | real encode on GPU hardware |
| Blender | `501` when absent, path resolution | real scene render with Blender installed |
| Redis/Celery | topology/routing, CI Redis ping | full prod stack under your load |
| Music / 3D characters | honest warning / `not_supported` labels | n/a — upload music; 3D generation not built |
