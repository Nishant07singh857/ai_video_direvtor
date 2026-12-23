# Architecture — AI Video Director

This document describes the system **as implemented** in this repository
(verified against the code on branch `fix/hardening-industry-gaps`). Where a
capability is opt-in, stubbed, or only partially wired, it says so. Operational
procedures live in [RUNBOOK.md](RUNBOOK.md); deployment in
[DEPLOYMENT.md](DEPLOYMENT.md); the HTTP contract in [API.md](API.md).

## 1. System overview

AI Video Director is a multi-user, AI-assisted nonlinear video-editing
workspace. A Next.js frontend talks to a FastAPI backend; long-running media
work (FFmpeg renders, AI analysis) is dispatched to Celery workers over Redis;
state lives in PostgreSQL (with pgvector) and in a shared media filesystem
volume. Optional integrations (S3 storage, an OpenAI-compatible LLM,
faster-whisper transcription, YOLO/OCR perception) are off by default and fail
honestly (`501`/unavailable) when not configured — they never fabricate output.

```text
                         ┌────────────────────────────────────────────┐
   Browser ──HTTPS──────▶│ Reverse proxy (operator-provided, TLS)     │
                         │  /            → frontend:3000              │
                         │  /api/ , /ws  → api:8000 (incl. WebSocket) │
                         └──────┬──────────────────────┬──────────────┘
                                │                      │
                     ┌──────────▼─────────┐  ┌─────────▼──────────────────┐
                     │ frontend           │  │ api (uvicorn, 2 workers    │
                     │ Next.js 14 / React │  │ in prod compose)           │
                     │ TypeScript,        │  │ FastAPI app: app.main      │
                     │ Tailwind, Zustand  │  │ 49 router modules under    │
                     └────────────────────┘  │ /api/v1 (+ /, /health,     │
                                             │ /metrics at root)          │
                                             └──┬───────┬───────┬─────────┘
                                                │       │       │
                          ┌─────────────────────┘       │       └───────────────┐
                          ▼                             ▼                       ▼
                 ┌─────────────────┐         ┌──────────────────┐     ┌──────────────────┐
                 │ PostgreSQL 16   │         │ Redis 7          │     │ Shared volumes   │
                 │ + pgvector      │         │ Celery broker +  │     │ media_data       │
                 │ (56 ORM tables, │         │ result backend + │     │ (/data/media)    │
                 │ Alembic-managed)│         │ JWT JTI denylist │     │ backups_data     │
                 └─────────────────┘         └───────┬──────────┘     │ (/data/backups,  │
                                                     │                │ api only),       │
                        ┌────────────────────────────┼───────────┐    │ hf_cache         │
                        ▼                            ▼           ▼    └────────▲─────────┘
               ┌────────────────┐          ┌──────────────┐ ┌──────────────┐   │
               │ worker-render  │          │ worker-ai    │ │ worker-      │   │
               │ queues:        │          │ queue:       │ │ maintenance  │   │
               │ render_gpu,    │          │ ai_analysis  │ │ queue:       │   │
               │ rendering      │          │ concurrency 2│ │ maintenance  │   │
               │ concurrency 2  │          │              │ │ concurrency 1│   │
               │ FFmpeg/ffprobe │          │ analysis,    │ │ cleanup      │   │
               └────────────────┘          │ training     │ └──────────────┘   │
                                           └──────────────┘                    │
                        all workers + api mount media_data at MEDIA_STORAGE_ROOT┘

   Optional, off by default:  S3-compatible storage (STORAGE_PROVIDER=s3),
   OpenAI-compatible LLM (LLM_ENABLED), faster-whisper (TRANSCRIPTION_ENABLED),
   YOLO + OCR perception (PERCEPTION_ENABLED + requirements-perception.txt).
```

The reverse proxy is **not** in this repo: `docker-compose.prod.yml` publishes
`api` on `:8000` and `frontend` on `:3000` and expects the operator to
terminate TLS in front of them (see DEPLOYMENT.md §5). There is no public
static `/media` mount; media bytes are only served through authenticated
endpoints or expiring HMAC-signed URLs.

## 2. Components

### 2.1 Frontend (`frontend/`)

Next.js 14 (App Router) + React 18 + TypeScript + Tailwind CSS + Zustand.
Pages live in `frontend/src/app/` (`/login`, `/register`, `/projects`,
`/projects/[id]`, `/admin`, `/review`, …); the API client is
`frontend/src/lib/api.ts` (axios, cookie auth + `X-CSRF-Token` header). The API
base URL comes from `NEXT_PUBLIC_API_URL`, which is **baked in at image build
time** (build arg in `docker/Dockerfile.frontend`) — changing it requires a
rebuild, not a restart. On `localhost`/`127.0.0.1` the client falls back to
`http://<hostname>:8000/api/v1`.

### 2.2 Backend API (`backend/app/`)

FastAPI application assembled in `backend/app/main.py`:

- `app/api/` — 49 router modules (auth, projects, media, editing, rendering,
  collaboration, admin, AI director/critic/memory, perception, …), all mounted
  under the hardcoded prefix `/api/v1` (some with an extra segment, e.g.
  `/api/v1/rendering`, `/api/v1/admin/system` via the admin router's own
  `/system` prefix). Root routes: `GET /`, `GET /health`, `GET /metrics`.
  One WebSocket: `WS /api/v1/collaboration/ws/projects/{project_id}`.
- `app/core/` — cross-cutting infrastructure: `config.py` (pydantic-settings),
  `database.py` (async SQLAlchemy engine/session), `security.py` (bcrypt
  password hashing, JWT issue/verify, JTI revocation), `dependencies.py`
  (current-user + project-role RBAC), `redis.py` (async Redis client),
  `backup.py` (project-scoped backup/restore + operator `pg_dump` helper),
  `recovery.py` (stalled-job sweep, temp-file cleanup), `timeline.py`
  (canonical timeline schema/normalisation), `logger.py` (structured JSON
  logging), `monitoring.py` (in-process metrics + Prometheus text),
  `observability.py` (dependency probes for health/metrics).
- `app/models/` — 56 SQLAlchemy tables (`__tablename__` count) across users,
  projects, timelines, media assets, render jobs/cache/presets, collaboration,
  analysis, perception events, billing, etc.
- `app/services/` — domain logic: FFmpeg compilation/rendering, preview/export,
  audio mixing, color grading, smart cut, multicam sync, interchange
  (EDL/FCPXML/XMEML/OTIO), AI director/critic, perception, transcription,
  storage abstraction (`services/storage/`), autosave, privacy/GDPR export.
- `app/workers/` — Celery app + task definitions (see §2.4).
- `backend/alembic/` — 14 explicit-DDL revisions covering all 56 tables,
  including `e1a2b3c4d5f6` which creates the pgvector `vector` extension.
  Migrations are the schema source of truth in production; the API container
  runs `alembic upgrade head` before starting uvicorn.

Request pipeline (middleware in `app.main`, outermost first): CORS
(`allow_credentials=True`, origins from `BACKEND_CORS_ORIGINS`, headers limited
to `Authorization`, `Content-Type`, `Range`, `X-CSRF-Token`) → observability /
security middleware (request-id assignment, per-IP rate limit, double-submit
CSRF guard for cookie-authenticated mutations, metrics + structured access
log, uniform error mapping: SQLAlchemy errors → `503`, unhandled → `500`) →
route handler → `get_db` session dependency (rolls back on exception, always
closes).

On startup (`lifespan`) the API seeds default render presets (idempotent,
failure is logged and skipped) and starts an in-process autosave background
service (300 s interval); shutdown stops autosave. Each uvicorn worker runs
its own autosave loop — harmless, but note it when reasoning about duplicate
background work at higher worker counts.

### 2.3 Data stores

| Store | Role | Notes |
|---|---|---|
| PostgreSQL 16 + pgvector (`pgvector/pgvector:pg16`) | All relational state; `video_shots.embedding` vector column | Async engine (`asyncpg`), pool 10 + overflow 10 per process, `pool_pre_ping`, recycle 1800 s, statement caches disabled. SQLite + `aiosqlite` is supported for tests/local dev only and is **rejected at startup in production**. |
| Redis 7 | Celery broker + result backend; JWT JTI revocation denylist (`revoked:jti:<jti>`, TTL = remaining token life) | Same `REDIS_URL` for all three roles. No persistence volume or password in prod compose (see DEPLOYMENT.md §6). |
| `media_data` volume at `MEDIA_STORAGE_ROOT` (`/data/media`) | Uploaded media, proxies, thumbnails, render outputs | Must be mounted at the **same path** in `api` and all three workers. Uploads are streamed with SHA-256 verification and atomic `.uploading` → rename writes. |
| `backups_data` volume at `BACKUPS_ROOT` (`/data/backups`) | Per-project backup ZIPs | Mounted **only** in `api`; code refuses a `BACKUPS_ROOT` inside `MEDIA_STORAGE_ROOT`. |
| `hf_cache` volume (`HF_HOME=/data/hf-cache`) | faster-whisper model cache | Model (~145 MB `base`) downloads on first transcription when enabled. |

Storage provider abstraction: `STORAGE_PROVIDER=local` (default) or `s3`
(`app/services/storage/`). S3 is **not** a drop-in multi-host replacement
today: several paths (signed-media streaming, backup media reads, render
output handling) resolve a local filesystem path via `get_path()`, which the
S3 backend does not implement. Treat local shared volume as the production
storage model until that gap is closed (see RUNBOOK.md §8).

### 2.4 Workers and queues

Celery app `ai_video_director` (`backend/app/workers/__init__.py`), broker and
result backend both `REDIS_URL`, JSON serialization, UTC. Topology
(`WORKER_QUEUE_TOPOLOGY`, also exposed at `GET /api/v1/admin/system/queues`):

| Queue | Worker service (prod) | Concurrency | Tasks |
|---|---|---|---|
| `render_gpu` (+ legacy `rendering`) | `worker-render` | 2 | `render_preview_job`, `render_export_job` |
| `ai_analysis` | `worker-ai` | 2 | `analyze_media_ai_job`, `train_model_registry_job` |
| `maintenance` (default queue) | `worker-maintenance` | 1 | `cleanup_old_renders`, `retry_failed_renders` |

Guardrails: `worker_prefetch_multiplier=1`, `worker_max_tasks_per_child=10`
(child recycles to bound FFmpeg/native memory growth), hard task time limit
7200 s, soft limit 6600 s, results expire after 24 h,
`broker_connection_retry_on_startup=True`.

Important honesty notes:

- **There is no Celery Beat scheduler** in either compose file and no
  `beat_schedule` in code. Maintenance tasks therefore never run on a timer;
  they run only if an operator dispatches them manually. Stalled-job recovery
  is likewise manual via `POST /api/v1/admin/system/recover`.
- `retry_failed_renders` is deliberately a no-op returning
  `{"retried_jobs": 0, ...}` — render retries are an explicit user action
  (`POST /api/v1/rendering/projects/{id}/renders/{job_id}/retry`), because
  `RenderJob` has no retry counter and automatic retries would be unbounded.
- Render dispatch (`app/api/rendering.py`): if `CELERY_ENABLED=false` or
  enqueueing raises, the API either returns `503 Render queue unavailable`
  (`RENDER_SYNC_FALLBACK=false`, the production setting) or runs the render
  as an in-process `asyncio` task in the API worker
  (`RENDER_SYNC_FALLBACK=true`, local-dev only). Note the fallback is
  fire-and-forget inside the web process: it dies with the worker and competes
  with request handling — never enable it in production.

### 2.5 Video engine (`video_engine/`)

Standalone package (timeline builder, FFmpeg compiler/renderer, SmartCut scene
detection, audio/vision analysis) imported by backend services. All
FFmpeg/FFprobe execution is list-form subprocess (no shell), with escaped
`drawtext`/`subtitles` filter inputs. Hardware encoders (`nvenc`, `qsv`,
`amf`, `videotoolbox`) are reported usable only after a runtime 1-frame test
encode passes; otherwise rendering falls back to CPU `libx264`. No GPU is
required, and none is claimed when absent
(`GET /api/v1/rendering/capabilities` reports the probe result).

### 2.6 AuthN / AuthZ model (summary; contract in API.md)

- JWT (`HS256` by default, `ALGORITHM` configurable), 30-minute default expiry
  (`ACCESS_TOKEN_EXPIRE_MINUTES`), claims `sub` (user UUID), `exp`, `jti`.
  No refresh token: expiry means re-login.
- Two transports: `HttpOnly` `access_token` cookie (`SameSite=Lax`, `Path=/`,
  `Secure` in production) for browsers, and `Authorization: Bearer <token>`
  for API clients. Login returns the token in the body **and** sets cookies.
- Logout revokes the token's `jti` in Redis (process-local TTL map as
  fallback). Revocation checks **fail open** if Redis is unreachable (see
  RUNBOOK.md §5.2) — a logged-out token may work until expiry during a Redis
  outage.
- CSRF: double-submit `csrf_token` cookie vs `X-CSRF-Token` header, enforced
  only for cookie-authenticated mutations (Bearer requests are exempt, as are
  login/register and the collaboration review-link prefix).
- RBAC: project roles `viewer < reviewer < editor < admin < owner`
  (`app/core/dependencies.py`); non-members get `404` (existence is not
  leaked), insufficient role gets `403`. `is_superuser` gates only
  `GET /api/v1/admin/system/audit-log` today — other `/admin/system/*`
  endpoints require any authenticated user or project ownership (see API.md
  §6; this contradicts older README wording).
- Media delivery: authenticated stream endpoint, or HMAC-SHA256 signed URLs
  (`/api/v1/media/{id}/signed-url` → `/signed?expires=&kind=&sig=`, TTL
  30–3600 s, default 300 s, kinds `source|proxy|thumbnail`). The signing key
  is `SECRET_KEY` — rotating it invalidates all outstanding signed URLs and
  JWTs. A signed URL with no accompanying token is a bearer capability: anyone
  holding the URL can fetch until expiry.

## 3. Data flows

### 3.1 Editing request

Browser → proxy → API middleware (request id, rate limit, CSRF) → handler →
RBAC check (`require_project_role`) → service → async SQLAlchemy → PostgreSQL.
Timeline writes use optimistic locking: the client sends `expected_version`;
a stale write returns `409 Conflict` instead of silently overwriting.

### 3.2 Upload

`POST /api/v1/projects/{id}/media` (multipart) streams the body to
`MEDIA_STORAGE_ROOT` as a `.<name>.uploading` temp file, verifies SHA-256,
atomically renames into place, probes with FFprobe, and records a
`MediaAsset` row. `MAX_UPLOAD_SIZE` defaults to 5 GiB. Orphaned `.uploading`
files older than 12 h are removed by the recovery sweep
(`POST /api/v1/admin/system/recover`), not automatically.

### 3.3 Render

`POST /api/v1/rendering/projects/{id}/timelines/{tid}/preview|export` (202)
creates a `RenderJob` row, then dispatches `render_preview_job` /
`render_export_job` to the `render_gpu` queue (or the dev sync fallback, or
`503` — see §2.4). The worker compiles the canonical timeline to an FFmpeg
filter graph, executes FFmpeg against files on the shared `media_data`
volume, writes the output back to the same volume, and updates the job row
(status, output storage key, error message). A SHA-256 `RenderCache` can
short-circuit identical renders. Clients poll
`GET /api/v1/rendering/jobs/{job_id}/progress` (or the SSE
`progress-stream`) and download via the authenticated render download
endpoint. Job state in PostgreSQL is the source of truth; Celery results are
only a dispatch receipt (24 h expiry).

### 3.4 AI analysis / transcription / perception

Analysis and model-training jobs run on `ai_analysis`. Transcription
(faster-whisper) and perception (YOLO + OCR) are opt-in: when disabled or
their dependencies are missing, endpoints return honest `501` responses.
Enabling them may download model weights on first explicit use (whisper
`base` ≈145 MB into `hf_cache`; YOLO weights per `PERCEPTION_YOLO_MODEL`) —
never implicitly in a request path while disabled. The optional LLM
(`LLM_ENABLED` + OpenAI-compatible `LLM_API_URL`/`LLM_MODEL`) drafts story
text that is validated against grounded perception events; ungrounded output
is rejected and a deterministic fallback is used. No model weights are
bundled in the repo or images.

### 3.5 Collaboration

`WS /api/v1/collaboration/ws/projects/{project_id}` authenticates via
`?token=` query parameter or the `access_token` cookie, checks project
membership, then broadcasts cursor/lock/comment/presence events to peers in
an **in-process** room registry. Consequences: rooms do not span API workers
or replicas (two users landing on different uvicorn workers will not see each
other), and the WebSocket path verifies signature/expiry/membership but does
**not** check the JTI denylist, so a logged-out token can still open a socket
until it expires. Both are known limitations; see API.md §7.

### 3.6 Backup / restore

`POST /api/v1/admin/system/projects/{id}/backup` writes
`project_<uuid>_<UTC stamp>.zip` to `BACKUPS_ROOT` containing a
**project-scoped** row dump (`project_scoped_dump.json` — FK closure of that
project only, never a whole-database dump, so one user's backup cannot leak
another's data), the project's media bytes, and `manifest.json` with SHA-256
checksums. Restore verifies every checksum before applying, rebuilds
project/media/timelines, and inserts missing scoped rows in FK order,
reporting `scoped_rows_restored` / `scoped_rows_skipped` honestly. Legacy
whole-DB-dump archives are detected and **not** applied. A separate operator
`pg_dump` helper (`DatabaseBackupManager.dump_full_database_sql`) exists for
full-database disaster recovery; it passes the password via `PGPASSWORD`,
never argv — but it is **not exposed via any API endpoint or CLI**; operators
run `pg_dump` themselves (RUNBOOK.md §7).

## 4. Observability architecture

- **Logs**: structured JSON, one object per line on **stdout**
  (`app/core/logger.py`; `configure_logging()` is called at API import).
  Minimum fields `timestamp` (UTC ISO-8601), `level`, `logger`, `message`;
  request-scoped lines carry `request_id` (echoed in the `X-Request-ID`
  response header; inbound ids are sanitised to `[A-Za-z0-9._-]{1,64}`).
  Alert-ready records carry `"alert": true` plus a stable `event` name
  (`http_5xx`, `unhandled_exception`, `dependency_down`, `rate_limited`, …).
  There is no log file in the containers — collect container stdout.
  (The repo-root `logs/` directory holds a legacy correction log, not
  application logs.)
- **Metrics**: in-process collector (`app/core/monitoring.py`) exposed as
  Prometheus text at unauthenticated `GET /metrics` (route templates only,
  no ids/secrets) and as authenticated JSON at
  `GET /api/v1/admin/system/metrics`. Series include
  `http_requests_total{method,route,status}`, `http_errors_total` (5xx),
  `http_request_duration_seconds` histogram, `http_requests_in_flight`,
  `http_rate_limited_total`, `job_queue_depth{status}` +
  `job_queue_depth_available` (0 when the DB read fails — never a fabricated
  zero depth), and legacy `api_*` aggregates. **Metrics are per-process**:
  with 2 uvicorn workers a scrape sees only the worker that answered, and
  counters reset on restart. Aggregate across workers/replicas in Prometheus
  (`sum by (...)`) and use `rate()`, not absolute values.
- **Health probes** (`app/api/health.py` + `app/core/observability.py`):
  liveness never touches dependencies; readiness gates on DB + writable
  storage (plus Redis + a live Celery worker when `CELERY_ENABLED=true`);
  FFmpeg is reported but does not gate readiness. Probe payloads never
  contain connection strings, exception text, or absolute paths. Details and
  alert wiring in RUNBOOK.md §3/§9.

## 5. Scaling characteristics and known bottlenecks

| Dimension | Current behaviour | Implication |
|---|---|---|
| API tier | Stateless except: metrics, collaboration rooms, local JTI fallback, autosave loop (rate limits + render admission lock are Redis-backed, shared across processes; in-process fallback only while Redis is unreachable) | Horizontal scale works for REST; metrics must be aggregated, WS rooms fragment. |
| Workers | Queue-separated; render concurrency 2, AI 2, maintenance 1 in prod compose | Scale by adding worker replicas per queue; render throughput is CPU/GPU- and disk-bound, keep prefetch=1. |
| Database | Pool 10+10 **per process**; prod compose runs 2 API workers + 5 worker child processes (2+2+1 concurrency) | Worst-case connections ≈ 7 processes × 20 = 140 before overflow behaviour matters — size PostgreSQL `max_connections` / PgBouncer accordingly before scaling replicas. Note asyncpg statement caches are disabled (PgBouncer transaction-mode compatible). |
| Media storage | Single shared filesystem volume | Single-host (or NFS-like shared FS) constraint; the main blocker to multi-host scale until S3 paths are completed (§2.3). |
| Redis | One instance: broker + results + denylist, no persistence/auth in prod compose | Loss = queued tasks + results + revocations gone; jobs stuck `QUEUED/RUNNING` in DB need the recovery sweep. Put Redis on a private network; add AUTH/TLS + persistence for real production. |
| Migrations | API container runs `alembic upgrade head` on every start | Fine for one API container; with multiple API replicas they race — run migrations as a one-off job before rolling out (DEPLOYMENT.md §7). |
| Rate limiting | Redis sliding window (atomic Lua), 240 req/min/IP global + strict auth buckets, probe paths exempt, disabled in `test` env; per-process fallback while Redis is down | Behind a proxy, `request.client.host` is the proxy unless the proxy/uvicorn is configured with forwarded-header trust — all users may share one bucket. Set this deliberately (DEPLOYMENT.md §5). |

## 6. Trust boundaries

1. **Browser ↔ proxy ↔ API**: TLS terminated at the operator's proxy; cookies
   are `Secure` only when `ENVIRONMENT=production|prod`, so production must
   run with that setting *and* HTTPS in front.
2. **API/workers ↔ PostgreSQL/Redis**: credentials via environment only;
   production startup rejects placeholder `SECRET_KEY`, `DEBUG=true`,
   wildcard CORS, SQLite, and default `postgres:postgres` credentials
   (`app/core/config.py`).
3. **Media/backups**: no public static mount; backups outside the media root
   and mounted only in `api`; signed URLs are short-lived bearer capabilities.
4. **Subprocesses**: FFmpeg/FFprobe/pg_dump invoked list-form, no shell;
   user-controlled filter text is escaped.
5. **Optional egress**: LLM endpoint, S3 endpoint, and model-weight downloads
   (Hugging Face / YOLO) are the only outbound calls, all opt-in.
