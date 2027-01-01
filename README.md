# AI Video Director

AI-assisted nonlinear video editing workspace built with **FastAPI**, **Next.js 14**, **SQLAlchemy (async)**, **Alembic**, and **FFmpeg/FFprobe**.

[![CI](https://github.com/Nishant07singh857/ai_video_direvtor/actions/workflows/ci.yml/badge.svg)](https://github.com/Nishant07singh857/ai_video_direvtor/actions)

## Documentation

- [Architecture](docs/ARCHITECTURE.md) — system diagram, components, data flow, scaling limits.
- [Deployment](docs/DEPLOYMENT.md) — environment-variable reference, production Compose steps, security checklist.
- [Runbook](docs/RUNBOOK.md) — start/stop, health checks, common failures, backup/restore, alert signals.
- [External Integrations](docs/INTEGRATIONS.md) — per-integration setup (env vars, cost, how to verify live) and honest limits: LLM, perception/Whisper, S3, GPU/NVENC, Blender, music, 3D, Redis.
- [API Overview](docs/API.md) — auth flow, versioning, error shape, rate limits (per-endpoint reference: `/openapi.json` on a running server).

## Capabilities

### Security, Storage & Operations
- **Authentication & RBAC:** JWT (`HS256`) with JTI token revocation (Redis denylist + process-local fallback), `HttpOnly` `access_token` cookies (`SameSite=Lax`, `Path=/`), double-submit `X-CSRF-Token` validation on cookie-authenticated mutations, Bearer token support, project ownership & team roles (`owner | admin | editor | reviewer | viewer`), and superuser-gated `/admin/system/*` operations.
- **Private Media Delivery:** No public static `/media` mount. Uploads stream with SHA-256 verification and atomic writes; playback/download uses authenticated endpoints or expiring HMAC-signed URLs (`/api/v1/media/{id}/signed-url`, `/api/v1/media/{id}/signed`).
- **Backup & Disaster Recovery:** Private `BACKUPS_ROOT` (outside `MEDIA_STORAGE_ROOT`) storing ZIP archives with a project-scoped row dump (never a whole-database dump), project media files, and SHA-256 `manifest.json` verification; restore applies the scoped rows. A separate operator `pg_dump` helper passes credentials via `PGPASSWORD`, never argv.
- **Monitoring & Governance:** `/admin` console surfacing live HTTP metrics, encoder probes, queue topology (`render_gpu`, `ai_analysis`, `maintenance`), stalled job recovery, and GDPR export/privacy controls.

### Editing, Video Engine & AI
- **Multi-Track Canonical Timeline:** Normalized `tracks[].clips[]` schema with optimistic locking (`expected_version` -> `409 Conflict`), snapshot-based undo, split/ripple-delete, Ripple/Roll/Slip/Slide trims (`trim-advanced`), J/K/L shuttle controls, and frame stepping.
- **FFmpeg Compilation & GPU/CPU Rendering:** List-form `FFmpeg`/`FFprobe` subprocess execution with escaped `drawtext`/`subtitles` filter inputs, runtime hardware encoder probing (`nvenc`, `qsv`, `amf`, `videotoolbox`) with `libx264` fallback, SHA-256 `RenderCache` hit/miss reuse, and queued `POST /api/v1/rendering/jobs` Celery or sync-fallback dispatch.
- **Audio, Color, Graphics & Multicam:** Multi-track `AudioMixer` (dB gain normalization, fades, ducking), `ColorWheels` & Lumetri grading (`eq` + `colorbalance`), compositing transforms, `xfade` transitions, FFmpeg 8kHz mono PCM + NumPy FFT cross-correlation multicam audio sync, Pillow image/thumbnail processing, and EDL/FCPXML/XMEML/OTIO interchange.
- **AI & Analysis Tools:** FFmpeg Smart Cut (scene/silence detection), opt-in transcript/caption endpoints via pinned faster-whisper==1.2.1 (CPU int8, default `small` model ~244MB; transcription is off by default — set `TRANSCRIPTION_ENABLED=true` to enable it, and only then may the model download on first use; while it is off or the model cannot load, endpoints return honest `501`/transcription-unavailable errors, never fake captions and never an implicit model download in the request path), deterministic/heuristic AI Director with perception storyline (YOLO object detection + OCR + faster-whisper transcript events grounded into story candidates/sequence roles; `PERCEPTION_ENABLED=true` by default in code + `pip install -r backend/requirements-perception.txt` for the optional deps -- the shipped Docker image does not install them, so prod perception degrades honestly -- honest `501`/skip notes when disabled/deps missing, weights download only on first explicit run; YOLO COCO classes detect generic objects/people/vehicles, not named characters; LLM story writer only when `LLM_ENABLED=true` configured, validated against grounded events with deterministic fallback), Cinematic Reasoning, AI Critic, and Natural Language command parser (`apply=False` JSON Patch preview + explicit `applyEdit` confirmation), plus optional OpenAI-compatible LLM integration (`LLM_ENABLED=true`) and NumPy Ridge preference training (`model_training.py`). *No local HuggingFace model weights are bundled.*

## Repository Layout

```text
ai-video-director/
├── backend/                  # FastAPI application (51 API modules; 343 routes, CI-asserted EXPECTED_ROUTE_COUNT 2026-12-29)
│   ├── app/
│   │   ├── api/              # Authenticated REST & WebSocket route modules
│   │   ├── core/             # Config, security/JWT, dependencies, backup, timeline, DB
│   │   ├── models/           # 59 SQLAlchemy ORM tables
│   │   ├── services/         # Domain, FFmpeg, AI, preset & storage services
│   │   └── workers/          # Celery task definitions & separated queues
│   ├── alembic/              # 17 explicit-DDL (frozen) Alembic revisions covering all 59 ORM tables
│   └── tests/                # Pytest backend & FFmpeg E2E test suites
├── frontend/                 # Next.js 14 + TypeScript + Tailwind + Zustand
│   ├── src/
│   │   ├── app/              # App Router pages (/login, /register, /projects, /projects/[id], /admin, ...)
│   │   ├── components/       # 50 TSX files in components/ (60 under frontend/src, 2026-12-29)
│   │   └── lib/              # Axios API client (CSRF + cookie auth), stores, types
│   └── e2e/                  # Playwright Chromium/Chrome E2E tests
├── video_engine/             # Standalone FFmpeg compiler, renderer, SmartCut & timeline builder
├── docker/                   # Dockerfiles and dev Compose stack
├── docker-compose.prod.yml   # Production Compose stack (shared media_data volume, non-root API)
└── .env.example              # Documented environment configuration template
```

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | FastAPI, Python 3.11+, SQLAlchemy 2 (async), Alembic |
| Frontend | Next.js 14, TypeScript, Tailwind CSS, Zustand |
| Video Engine | FFmpeg / FFprobe (list-form subprocesses), NumPy, Pillow |
| AI / Speech | Rule-based/NumPy heuristics, optional OpenAI-compatible `LLM_API_URL`; opt-in faster-whisper==1.2.1 speech-to-text (`TRANSCRIPTION_ENABLED=true`, off by default; no model weights bundled) |
| Database | PostgreSQL 16 + pgvector (`pgvector/pgvector:pg16`, production), SQLite + `aiosqlite` (tests / local dev) |
| Queue / Cache | Redis + Celery (`render_gpu`, `ai_analysis`, `maintenance`) |
| Auth | `HttpOnly` `access_token` cookie + `X-CSRF-Token` double-submit + Bearer JWT (`HS256`) |

## Local Development Setup

Two different env files, do not mix them up:

- **Local backend dev (no Docker):** `cp backend/.env.example backend/.env`
  (development values, local SQLite, sync render fallback). The backend
  reads `backend/.env` regardless of the working directory.
- **Production Docker Compose:** `cp .env.example .env` at the repo root
  and fill real secrets (compose reads the root `.env`). That template is
  production-shaped (Postgres host `db`, placeholder secrets rejected at
  startup) and will not work for a bare local `uvicorn`.

### 1. Required & Core Environment Variables

See [`.env.example`](.env.example) for the complete reference (every
`Settings` field; prod compose forwards the same set via one anchor):

- `SECRET_KEY`: Signing secret (`>= 32` chars; staging/production startup
  rejects missing, short, or placeholder secrets; empty in development =
  ephemeral per-process key).
- `DATABASE_URL` / `DATABASE_URL_SYNC`: async/sync DB URLs (local dev
  SQLite defaults are in `backend/.env.example`).
- `MEDIA_STORAGE_ROOT`: Local storage directory for uploaded media and rendered outputs.
- `BACKUPS_ROOT`: Private directory for project backup ZIPs (must be outside any public mount).
- `REDIS_URL`: Redis connection string (`redis://localhost:6379/0`) for Celery and JTI revocation.
- `BACKEND_CORS_ORIGINS`: Comma-separated allowed origins (e.g. `http://localhost:3000`; never `*` in staging/production).
- `CELERY_ENABLED`: `true` in worker-backed deployments, `false` for local dev without Celery workers (staging/production reject `false` + sync fallback).
- `RENDER_SYNC_FALLBACK`: `true` for local single-process preview/export fallback when Celery is disabled; set `false` in production so missing workers fail loudly with `503`.
- `NEXT_PUBLIC_API_URL` *(frontend)*: Build/runtime API base URL. In browser on `localhost`/`127.0.0.1` it resolves to `http://<hostname>:8000/api/v1`; for remote TLS deployments set `https://api.example.com/api/v1` or put `/api/v1` behind a reverse proxy.
- Optional: `STORAGE_PROVIDER` (`local` or `s3`; `s3` requires `S3_BUCKET`/`S3_ACCESS_KEY`/`S3_SECRET_KEY` in staging/production), `S3_*`, `LLM_ENABLED`, `LLM_API_URL`, `LLM_API_KEY`, `POSTGRES_*`, `TRANSCRIPTION_ENABLED` (opt-in faster-whisper speech-to-text, default `false`; enabling it may download the ~244MB `small` model on first use).

### 2. Backend

```bash
cp backend/.env.example backend/.env   # from repo root, once
cd backend
pip install -r requirements.txt        # runtime; requirements-dev.txt adds pytest
python ../scripts/seed_demo_project.py # creates SQLite tables + demo user/project (idempotent)
uvicorn app.main:app --reload --port 8000
```

Notes that used to break this path: Alembic migrations are Postgres-only
(`gen_random_uuid()` defaults), so `alembic upgrade head` does **not** work
against local SQLite -- the seed script creates the SQLite tables
(`create_all`, dev only). For Postgres locally, start the dev compose DB
(`docker compose -f docker/docker-compose.yml up -d postgres redis`), point
`DATABASE_URL` at it, and only then run `alembic upgrade head`. Demo login:
`demo@ai-video-director.local` / `demo12345` unless overridden (demo-only,
change it).

### 3. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. Interactive API docs are available at `http://localhost:8000/docs`.

### 4. Production Deployment Notes (`docker-compose.prod.yml`)

- Mount the same named `media_data` volume at `MEDIA_STORAGE_ROOT` across `api`, `worker-render`, `worker-ai`, and `worker-maintenance`.
- Keep `RENDER_SYNC_FALLBACK=false` and `CELERY_ENABLED=true` so rendering runs inside dedicated workers rather than API web workers.
- Terminate TLS at a reverse proxy (Nginx/Caddy/Traefik) forwarding `/` -> frontend `:3000` and `/api/` + WebSockets -> backend `:8000` so `Secure`, `HttpOnly`, `SameSite=Lax` cookies work over HTTPS.
- Inspect [`docker-compose.prod.yml`](docker-compose.prod.yml) and ensure strong non-default `POSTGRES_PASSWORD`, `SECRET_KEY`, and `BACKEND_CORS_ORIGINS` before deploying.

### 5. External Systems: Honest Limits

Full setup/cost/live-verification guide: [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md). Live state of every integration: authenticated `GET /api/v1/integrations/status` (secret-free; `available` = configured + locally detectable, not proof a live external call succeeds). Covered by `backend/tests/test_phase4_external.py` + `test_integrations_status.py`; what those tests do and do not prove:

- **LLM (opt-in, no bundled model):** only when `LLM_ENABLED=true` with `LLM_API_URL` + `LLM_MODEL` pointing at an OpenAI-compatible chat-completions endpoint. Tests drive `call_llm` against a local stub server and validate story drafts against grounded perception evidence (hallucinated shot IDs/timestamps/entities are rejected) — they do not prove any real provider's output quality. Disabled/unconfigured or provider errors fail visibly (`501`/error), never with invented text.
- **S3 storage (`STORAGE_PROVIDER=s3`):** requires a real bucket + credentials (`S3_*` only; no default bucket). Tests use botocore's Stubber to verify request shaping and error mapping (missing key -> `None`/`False`, permission errors propagate); no live AWS/MinIO bucket is exercised.
- **Redis + Celery:** production rendering/AI queues (`render_gpu`, `ai_analysis`, `maintenance`) need a real Redis broker and running workers. **Production requires `REDIS_PASSWORD`** (strong, unique) with the same password embedded in `REDIS_URL` (`redis://:<password>@redis:6379/0`); prod compose enforces `--requirepass` + AOF persistence and startup rejects placeholder passwords. Passwordless Redis is local-dev only — anyone with Redis access can inject Celery tasks; without them, dispatch fails or (local dev only) falls back to sync rendering when `RENDER_SYNC_FALLBACK=true`. Tests verify topology/registration/routing and eager dispatch, plus honest connection failure — not a live broker round-trip (CI separately pings a real Redis service).
- **GPU encoding:** hardware encoders (`nvenc`/`qsv`/`amf`/`videotoolbox`) are reported usable only after a runtime 1-frame FFmpeg test passes; a compiled-in encoder on a GPU-less host is reported compiled-but-unusable, and rendering falls back to CPU `libx264`. No GPU is required, and none is claimed when absent.
- **Whisper transcription / captions (opt-in):** off by default (`TRANSCRIPTION_ENABLED=false`). Easy setup: `python scripts/download_whisper_model.py` (default `small` ~244MB, Hindi-usable; `--size tiny` ~75MB for a quick test), then set the printed env (`TRANSCRIPTION_ENABLED=true` + model dir) and restart. Nothing downloads implicitly. While off or unavailable, endpoints return honest `501`/unavailable results, never fake captions.
- **Perception (YOLO+OCR):** on by default with graceful degradation. Light route: `pip install -r backend/requirements-perception.txt` + `python scripts/download_perception_model.py` (pinned YOLO ONNX ~9.4MB, SHA-256 verified, into `./models/`; no torch). Hook/climax roles then follow perception salience. YOLO COCO classes are generic (person/cat/teddy bear), not named characters; runs are synchronous and capped at `PERCEPTION_MAX_FRAMES` (900) sampled frames. No route ready -> per-kind skip notes / honest `501`, never fake detections.
- **3D — effects, not character generation:** parallax/perspective/cube/3D-text effects on your footage are built in. **Asal 3D character/scene generation is not in this product** (it needs an external video/3D model) and is labelled `not_supported`, never faked. A real Blender scene render route exists if you install Blender yourself (`BLENDER_PATH` or PATH; absent -> honest `501`).
- **Music — upload only:** no bundled library, no music generation. Upload an audio file and it is laid as a ducked background track; request music without a file and you get a warning, never fake music.
- **Animation — default ON, video sad/static nahi:** har template/auto-editor render me lively animation default chalti hai (Mazedaar style): photo Ken Burns zoom/pan (background mode me bhi), card entrance bounce/pop/slide/flip har slot alag, text pop/bounce/typewriter/word-by-word/glow, background confetti/stars/shapes/pulse/gradient-shift, beat par animated transition (zoom punch/whip pan/cube flip). Video Banao panel ke Animation section se style (Mazedaar/Professional/Shaant), speed, intensity badlo ya band karo; bolkar bhi — "animation tez karo", "bounce animation lagao", "animation band karo".
- **Background — har template par user ki pasand:** Video Banao panel ke Background section se (ya bolkar — "background neela karo") har template/auto-editor render ka background badal sakte ho: solid rang (koi bhi hex), gradient (preset/custom + direction), apni upload ki photo/video (loop hoti hai), main photo ka blurred version, ya transparent. Adjust: fit/fill/stretch, background zoom + position X/Y, blur, brightness, opacity, dark/light overlay, main photo/video ka size + position; poori video par ya sirf ek slot par. Galat rang/file par saaf 422 error — koi filter injection nahi (hex/numeric whitelist).
- **Docker Compose:** CI validates both compose files, builds both images, and boots the prod stack subset (db + redis + migrate + api) to `/health/ready`; a full boot with workers + frontend together remains an operator deployment step.

## Testing & Verification

```bash
# Backend suite (uses isolated SQLite DBs + real FFmpeg/FFprobe binaries)
cd backend
pip install -r requirements-dev.txt
python -u -m pytest tests/ -q --tb=short

# Backend static typecheck
python -m mypy app   # baseline config in backend/pyproject.toml; CI gate, no || true
python -m ruff check app tests

# Frontend typecheck & production build
cd frontend
npx tsc --noEmit
npm run build

# Frontend Playwright E2E (requires live backend :8000, frontend build/start, and Chrome/Chromium)
npx playwright test --reporter=list
```
