# Deployment — AI Video Director

Production deployment via `docker-compose.prod.yml`, environment reference
(from `backend/app/core/config.py` — the source of truth), scaling notes, and
a security checklist. Architecture: [ARCHITECTURE.md](ARCHITECTURE.md).
Operations: [RUNBOOK.md](RUNBOOK.md).

## 1. Prerequisites

- Docker Engine + Compose v2 on a Linux host. FFmpeg/FFprobe and
  `postgresql-client-16` are installed in the backend image
  (`docker/Dockerfile.backend`, Python 3.11 slim, non-root `appuser`);
  the frontend image is Node 20 Alpine, non-root `node`, multi-stage build.
- A reverse proxy (Caddy/Nginx/Traefik/ALB) for TLS — **not included** in
  this repo (§5).
- Disk for `postgres_data`, `media_data` (uploads + renders; size for your
  users' media, renders are large), `backups_data`, `hf_cache`.
- Outbound internet at build time (apt/pip/npm) and, only if enabled, at
  runtime for LLM/S3/model-weight downloads.

## 2. Environment variables

Settings are loaded by pydantic-settings from the process environment and a
`.env` file (`env_file=".env"`, case-insensitive, unknown keys ignored).
Compose passes variables explicitly per service — a variable set in your
shell/`.env` only reaches a container if `docker-compose.prod.yml` forwards
it. Prod compose forwards the full Settings set (incl. `LLM_*`, `S3_*`,
`PERCEPTION_*`, `BLENDER_PATH`) to api + workers; parity is asserted by
`backend/tests/test_arch_hardening.py`. Per-integration setup/cost/live
verification: [INTEGRATIONS.md](INTEGRATIONS.md).

### 2.1 Application settings (`backend/app/core/config.py`)

| Variable | Default | Required / notes |
|---|---|---|
| `APP_NAME` | `AI Video Director` | Display name in health payloads. |
| `ENVIRONMENT` | `development` | `development` \| `test` \| `production` (`prod` also recognised). Only `development` gets ephemeral secret/SQLite defaults; `production` enables strict validation + `Secure` cookies. **Set `production` in prod** (compose does). |
| `DEBUG` | `false` | Must be `false` in production (startup rejects `true`); also toggles SQLAlchemy echo. |
| `API_V1_PREFIX` | `/api/v1` | **Cosmetic trap**: routers are mounted at hardcoded `/api/v1` in `app/main.py`; this setting is only used to build signed-media URL strings. Changing it breaks signed URLs without moving any route. Leave it. |
| `PUBLIC_API_URL` | `http://127.0.0.1:8000` | Defined in config; not referenced elsewhere in backend/frontend code today. |
| `DATABASE_URL` | *(empty)* | Async SQLAlchemy URL, e.g. `postgresql+asyncpg://user:pass@db:5432/ai_video_director`. Required outside `development`; SQLite and `postgres:postgres` credentials rejected in production. In prod compose it is constructed from `POSTGRES_*` (see §2.2) — you do not set it directly there. |
| `DATABASE_URL_SYNC` | *(empty)* | Sync URL for Alembic/`pg_dump` helper, e.g. `postgresql://user:pass@db:5432/...`. If empty, derived from `DATABASE_URL` (`+asyncpg` stripped; SQLite mapped to sync sqlite). |
| `REDIS_URL` | `redis://localhost:6379/0` | Celery broker + result backend + JWT denylist. Required by prod compose (`${REDIS_URL:?}`). **In production it must embed the Redis password**: `redis://:<REDIS_PASSWORD>@redis:6379/0` (same value as `REDIS_PASSWORD` below); placeholder passwords are rejected at startup. `rediss://` for TLS Redis. Passwordless is local-dev only. |
| `SECRET_KEY` | *(empty)* | JWT signing + signed-media HMAC key. Required outside `development`; ≥32 chars and not a known placeholder in production. Generate: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`. Rotating logs everyone out (RUNBOOK §6.2). |
| `ALGORITHM` | `HS256` | JWT algorithm. Changing it invalidates existing tokens; asymmetric algorithms would need key material the config does not provide — keep `HS256`. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Token + cookie lifetime. No refresh token exists; longer values widen the revocation-fail-open window (RUNBOOK §5.2). |
| `CSRF_ENABLED` | `true` | Double-submit CSRF for cookie-authenticated mutations. Keep `true`. |
| `BACKEND_CORS_ORIGINS` | `http://localhost:3000` | Comma-separated list or JSON array. Wildcard `*` rejected in production. Required by prod compose; set to your exact frontend origin(s), e.g. `https://app.example.com`. |
| `MEDIA_STORAGE_ROOT` | `./media` | Upload/render root. Prod compose default `/data/media` (shared `media_data` volume, api + all workers, same path everywhere). |
| `BACKUPS_ROOT` | `./backups` | Project backup ZIPs. Prod default `/data/backups` (`backups_data`, api only). Must not be inside `MEDIA_STORAGE_ROOT` (enforced). |
| `FFMPEG_PATH` / `FFPROBE_PATH` | *(unset → PATH lookup)* | Absolute paths if binaries are not on `PATH`. Health/readiness honour `FFMPEG_PATH`. |
| `MAX_UPLOAD_SIZE` | `5368709120` (5 GiB) | Per-upload cap in bytes. Also raise proxy body-size limits to match (§5). |
| `STORAGE_PROVIDER` | `local` | `local` or `s3`. See S3 caveat in §4 — local shared volume is the supported prod model today. Forwarded by prod compose. |
| `S3_ENDPOINT` | *(unset)* | S3-compatible endpoint (MinIO etc.). Forwarded by prod compose. |
| `S3_ACCESS_KEY` / `S3_SECRET_KEY` | *(unset)* | Or `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` (backend checks both). `S3_*` forwarded by prod compose. |
| `S3_BUCKET` | *(unset → `ai-video-director-media`)* | Or `AWS_S3_BUCKET`. `AWS_REGION` (default `us-east-1`) is also read directly from env. |
| `LLM_ENABLED` | `false` | Opt-in OpenAI-compatible LLM. Forwarded by prod compose. See INTEGRATIONS.md. |
| `LLM_API_URL` | *(unset)* | Chat-completions endpoint URL. Required (with model) when `LLM_ENABLED=true`; otherwise LLM features fail visibly. |
| `LLM_API_KEY` | *(unset)* | Provider key; secret-manager only. |
| `LLM_MODEL` | *(empty)* | Exact provider model id. |
| `LLM_TIMEOUT_SECONDS` | `60` | LLM HTTP timeout. (`.env.example` comments mention 30 as an example override; code default is 60.) |
| `ALLOW_MOCK_AI` | `false` | Allows mock AI responses where implemented. Keep `false` in production — honesty rule: no fabricated AI output. |
| `TRANSCRIPTION_ENABLED` | `false` | Opt-in faster-whisper (code and prod compose both default `false`); first use downloads the `TRANSCRIPTION_MODEL_SIZE` model (default `small`, ~244 MB; Hindi-usable — tiny garbled, base Urdu-script auto-normalized to Devanagari) to `HF_HOME`. Also `TRANSCRIPTION_LANGUAGE`, `TRANSCRIPTION_NORMALIZE_HINDI_SCRIPT`, all forwarded by prod compose. Set `true` explicitly to enable. |
| `TRANSCRIPTION_TIMEOUT_SECONDS` | `600` | Transcription job timeout. |
| `PERCEPTION_ENABLED` | `true` | YOLO+OCR storyline perception ON by default in code **and prod compose** (`${PERCEPTION_ENABLED:-true}`), graceful when routes are missing (per-kind skip notes; `501` only when nothing requested can run; `GET /perception/status` explains). Light route: `onnxruntime` + local YOLO `.onnx` (`PERCEPTION_YOLO_ONNX_MODEL`, never auto-downloaded) via `backend/requirements-perception.txt` (not in the prod image). `PERCEPTION_YOLO_BACKEND`, `PERCEPTION_LABEL_MAP="teddy bear=Monto"`, `HF_MODEL_ID`/`HF_API_TOKEN`, `MUSIC_BED_ENABLED` are forwarded by prod compose. See `docs/PERCEPTION_STORYLINE_MUSIC.md`. Set `false` to force off. |
| `PERCEPTION_YOLO_MODEL` | `yolo11n.pt` | Weights identifier; downloads on first explicit perception run. |
| `PERCEPTION_OCR_ENGINE` | `tesseract` | `tesseract` (light; binary + pytesseract) \| `paddleocr` \| `easyocr` (heavy). Also `PERCEPTION_YOLO_BACKEND=auto\|onnx\|ultralytics`, `HF_MODEL_ID`/`HF_API_TOKEN` (opt-in HF planner), `MUSIC_BED_ENABLED` (synthesized beds). |
| `PERCEPTION_SAMPLE_INTERVAL_SECONDS` | `2.0` | Frame sampling interval. |
| `PERCEPTION_CONFIDENCE_THRESHOLD` | `0.25` | Detection confidence floor. |
| `PERCEPTION_MAX_FRAMES` | `300` | Hard cap on sampled frames per run. |
| `RENDER_SYNC_FALLBACK` | `true` in code | **Must be `false` in production** (prod compose forces `false`): render dispatch then fails `503` when the queue is down instead of rendering inside the API process. `true` is for local dev without workers. |
| `BLENDER_PATH` | *(unset → PATH lookup)* | Optional external Blender binary for the real 3D scene render route. Not in the prod image — install it yourself; absent → honest `501`. Forwarded by prod compose. |
| `CELERY_ENABLED` | `false` in code | `true` in worker-backed deployments (prod compose forces `true`); readiness then gates on Redis + a live worker. |
| `CELERY_TASK_ALWAYS_EAGER` | `false` | Celery eager mode (tests). Never enable in production. |

### 2.2 Compose / infrastructure variables (not app settings)

| Variable | Used by | Notes |
|---|---|---|
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `db` service; interpolated into `DATABASE_URL`/`DATABASE_URL_SYNC` for api/workers | All required (`${...:?}`) in prod compose. Strong password; changing it after first init requires changing it in PostgreSQL too — the env var alone does not rotate an existing database's password. |
| `REDIS_PASSWORD` | `redis` service | **Required in production** (`${REDIS_PASSWORD:?}`): prod compose runs Redis with `--requirepass $REDIS_PASSWORD`, AOF persistence (`redis_data` volume), `noeviction`, port unpublished. The password embedded in `REDIS_URL` must match it exactly. Generate a strong unique value; never reuse the placeholder. |
| `NEXT_PUBLIC_API_URL` | `frontend` build arg + runtime env | Required in prod compose. Baked into the JS bundle at build time: set to the public API base, e.g. `https://api.example.com/api/v1`, or `/api/v1` if the proxy serves API and frontend on one origin (preferred — same-origin cookies/CSRF, no CORS). Changing it requires rebuilding the frontend image. |
| `HF_HOME` | api + workers (set in compose to `/data/hf-cache`) | Hugging Face cache dir for whisper model. |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_S3_BUCKET`, `AWS_REGION` | S3 backend (env-direct) | Alternatives to `S3_*`; see §2.1. |

`.env.example` (repo root) is the template for prod compose; `backend/.env.example`
and `docker/.env.example` cover local/dev-compose runs. Never commit a filled
`.env`. `.env.example` lists every Settings field (asserted in tests), including
the `PERCEPTION_*`, `HF_*`, music-bed and `BLENDER_PATH` variables (§2.1).

## 3. Production deploy (Compose)

```bash
git clone <repo> && cd ai_video_direvtor   # repo name as-is
cp .env.example .env
# Edit .env: strong SECRET_KEY (>=32 chars), POSTGRES_* ,
# REDIS_PASSWORD=<strong unique> and REDIS_URL=redis://:<same password>@redis:6379/0,
# BACKEND_CORS_ORIGINS=https://app.example.com,
# NEXT_PUBLIC_API_URL=https://app.example.com/api/v1   (same-origin proxy) or https://api.example.com/api/v1
# TRANSCRIPTION_ENABLED=true    # only if you want whisper on (default false)

docker compose -f docker-compose.prod.yml config   # validate interpolation; fails fast on missing required vars
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps       # wait for api healthy
curl -fsS http://127.0.0.1:8000/api/v1/health/ready
curl -fsS http://127.0.0.1:3000/ >/dev/null && echo frontend-ok
```

What happens: `db` (pgvector PG16) and `redis` start with healthchecks →
`api` starts, runs `alembic upgrade head` (creates pgvector extension via
migration), then `uvicorn --workers 2` → workers start against Redis →
`frontend` starts after `api` is healthy. All services `restart: always`,
backend/frontend run non-root, container healthchecks hit
`/api/v1/health/live` (api) and `/` (frontend).

First-user/superuser: register via the UI/API, then promote in SQL if needed
(RUNBOOK §6.4). There is no seed admin account and no default credentials —
any doc or script claiming otherwise is wrong.

Then put the reverse proxy in front (§5) and **close direct host access** to
`:8000`/`:3000` (firewall or bind to `127.0.0.1` in a compose override);
`db`/`redis` are not published by prod compose and must stay that way.

## 4. Optional features in production

- **Transcription**: off by default everywhere incl. prod compose (see §2.1). First
  transcription downloads the model into `hf_cache`; ensure egress + disk.
  Set `TRANSCRIPTION_ENABLED=false` to disable; endpoints then return `501`.
- **LLM**: set `LLM_ENABLED=true`, `LLM_API_URL`, `LLM_API_KEY`,
  `LLM_MODEL` in `.env` — prod compose forwards `LLM_*` to api + workers.
  Keep keys in a secret manager, not the repo. Verify via
  `GET /api/v1/integrations/status` + one real request (INTEGRATIONS.md).
- **Perception**: `PERCEPTION_*` is forwarded by prod compose, but the
  heavy deps are not in the prod image — rebuild the backend image with
  `backend/requirements-perception.txt`; flag alone returns honest `501`.
  Heavy (YOLO/OCR); budget CPU/RAM and expect first-run weight downloads.
- **S3 storage**: forwarding `S3_*`/`AWS_*` + `STORAGE_PROVIDER=s3` enables
  the S3 backend for save/open/delete/exists, but signed-media streaming,
  backup creation, and render paths resolve local filesystem paths
  (`get_path()` is unimplemented for S3) and will fail. Do not deploy S3 as
  the sole media store until those paths are completed; the shared
  `media_data` volume is the supported model. (Tests stub S3 request shaping
  only — no live bucket is exercised in CI.)

## 5. Reverse proxy / TLS requirements

Terminate TLS at your proxy and forward:

- `/` → `frontend:3000`
- `/api/` → `api:8000` (including `/api/v1/collaboration/ws/...` WebSocket
  upgrade)
- Decide explicitly whether `/health`, `/metrics`, `/docs`, `/openapi.json`
  (root paths on `api`) are public: default recommendation is **not public**
  — allow only monitoring/admin networks. If the frontend and API share one
  origin, `NEXT_PUBLIC_API_URL=/api/v1` and CORS becomes mostly moot (still
  set `BACKEND_CORS_ORIGINS` to the public origin).

Proxy settings that matter for this app:

- **Body size**: uploads up to `MAX_UPLOAD_SIZE` (default 5 GiB) — raise
  e.g. Nginx `client_max_body_size`, and disable request buffering for large
  uploads if your proxy supports it.
- **Timeouts**: render dispatch is async (202 + poll), but uploads,
  downloads, signed-media streaming, and SSE progress
  (`/rendering/jobs/{id}/progress-stream`) are long-lived — set generous
  read timeouts and disable response buffering for SSE.
- **Client IP / rate limiting**: the API rate-limits by `request.client.host`
  (240/min/IP/process). Behind a proxy that is the proxy's IP unless uvicorn
  trusts forwarded headers. If you enable `--proxy-headers` /
  `--forwarded-allow-ips` (via a compose command override), ensure the proxy
  is the only ingress and it overwrites `X-Forwarded-For` — otherwise clients
  can spoof IPs to evade limits. Pick one model deliberately; the default
  (shared bucket) will 429 legitimate users at modest scale.
- **Headers**: pass `Authorization`, `Cookie`, `X-CSRF-Token`, `Range`
  (media seeking), and `X-Request-ID` if you want edge-generated correlation
  ids honoured.

## 6. Scaling notes

- **API**: add replicas behind the proxy. Stateless for REST; per-process
  caveats: metrics fragment (scrape all
  replicas, aggregate), collaboration WebSocket rooms fragment (users on
  different replicas don't see each other; needs sticky sessions or a pub/sub
  backplane that does not exist yet), autosave loop runs per process.
  Migrations: with >1 API replica, do not let every replica run
  `alembic upgrade head` concurrently — run it once as a job, then start
  replicas with a command override that skips migration.
- **Workers**: scale per queue (`docker compose up -d --scale worker-render=3`
  or separate hosts). Keep prefetch 1; render scaling is bounded by
  CPU/GPU, shared-volume I/O, and DB connections. GPU hosts: the image has
  no CUDA runtime; hardware encoding requires host driver/device plumbing
  beyond this compose file — CPU `libx264` is the default reality.
- **Database**: pool is 10+10 per process. Count processes (API workers +
  worker children + replicas) × 20 against PostgreSQL `max_connections`
  (default 100 — prod compose's 7 processes can already exceed it under
  full overflow). Raise `max_connections` with matching memory, or put
  PgBouncer in front (asyncpg statement caches are disabled, so transaction
  pooling is viable).
- **Redis**: prod compose already runs it with `--requirepass
  $REDIS_PASSWORD` (required), AOF persistence on the `redis_data`
  volume, `noeviction`, and no published port. Still your duties:
  strong unique `REDIS_PASSWORD` with the same value embedded in
  `REDIS_URL`, private network only, TLS (`rediss://`) if Redis ever
  leaves the compose network, memory headroom for results (24 h expiry)
  + denylist. Redis loss = queue + revocation loss (RUNBOOK §5.2).
  Anyone with Redis access can inject Celery tasks — treat the password
  as code-execution-equivalent.
- **Storage**: `media_data` is a single-host volume. Multi-host requires
  shared filesystem (NFS etc. — watch locking/throughput for FFmpeg) or
  completing the S3 path (§4). Backups volume likewise.
- **Resource limits**: compose sets none. Set CPU/memory limits per service
  (especially `worker-render`/`worker-ai`: FFmpeg/whisper/YOLO are the OOM
  risk) and host log rotation (RUNBOOK §4) before calling it production.

## 7. Upgrade / rollback procedure

1. Read the diff for new migrations, env vars, and compose changes.
2. Full backup (RUNBOOK §7.2): DB dump + `media_data` + `backups_data` + env.
3. `docker compose -f docker-compose.prod.yml build` (new images, old still
   running).
4. Stop dispatch briefly if migrations are not backward-compatible:
   stop `frontend`/`api`, keep `db`/`redis` up.
5. `docker compose -f docker-compose.prod.yml up -d` — `api` runs
   `alembic upgrade head` on start. Watch `docker compose logs -f api` for
   migration success before it serves.
6. Verify: `/api/v1/health/ready` 200, `/api/v1/health` sane, login works,
   one project loads, one small render completes, queue depth drains.
7. Rollback: redeploy previous images **only if** migrations are backward-
   compatible; otherwise restore DB + volumes from step 2 and redeploy the
   previous version. There is no automated rollback or blue/green in this
   repo — the proxy is where you'd implement it.

CI (`.github/workflows/ci.yml`) gates: ruff + mypy, exact route-count
assert, pytest with coverage floor (SQLite), a PostgreSQL+Redis job running
real `alembic upgrade head` + `alembic check`, Docker image builds + compose
validation, frontend typecheck/lint/build, Playwright E2E. A full prod-stack
boot is an operator step, not a CI step — do the §3 verification on a staging
host for every release.

## 8. Security checklist

Before exposing to real users, verify each item (code-enforced items marked
✓code; the rest are operator duties):

- [ ] `ENVIRONMENT=production`, `DEBUG=false` ✓code (startup rejects debug).
- [ ] `SECRET_KEY` ≥32 random chars, from a secret manager, unique per
      environment ✓code (placeholder/short rejected). Rotation plan known
      (logs everyone out).
- [ ] Strong `POSTGRES_PASSWORD`; DB not published to host/network ✓compose.
- [ ] Redis not published ✓compose; AUTH (`REDIS_PASSWORD` +
      `--requirepass`) ✓compose and AOF persistence ✓compose — verify
      `REDIS_URL` embeds the same strong password (placeholder rejected
      ✓code), private network only, TLS if Redis leaves the compose
      network. Anyone with Redis access can inject Celery tasks — treat
      it as code-execution-equivalent.
- [ ] TLS everywhere via proxy; HTTP→HTTPS redirect; HSTS at proxy.
      Cookies become `Secure` only in production mode ✓code.
- [ ] `BACKEND_CORS_ORIGINS` = exact frontend origin(s), no wildcard
      ✓code. `CSRF_ENABLED=true` ✓default.
- [ ] Direct `:8000`/`:3000` host ports firewalled or localhost-bound;
      only the proxy is public.
- [ ] `/metrics`, `/docs`, `/openapi.json`, `/health*` restricted at proxy
      (unauthenticated by design; metrics/docs disclose surface area).
- [ ] `/api/v1/admin/system/*` understood: only `audit-log` is
      superuser-gated; stats/metrics/queues/deployment-check/recover accept
      any authenticated user (API.md §6). Restrict at proxy if unacceptable.
- [ ] `.env` not in git, file permissions tight, secrets not in images/logs.
      `LLM_API_KEY`/S3 keys via secret manager.
- [ ] Backups encrypted/off-host with tested restore (RUNBOOK §7);
      `BACKUPS_ROOT` outside media root ✓code, api-only mount ✓compose.
- [ ] Upload limits aligned: `MAX_UPLOAD_SIZE` + proxy body size; media
      served only via auth/signed URLs, no static mount ✓code.
- [ ] Rate-limit model decided (proxy IP vs forwarded headers, §5);
      consider edge rate limiting for auth endpoints — the app limit is
      Redis-backed (shared across replicas) with strict auth buckets,
      degrading to per-process only while Redis is unreachable.
- [ ] Container/resource limits + log rotation set (§6); images rebuilt
      regularly for base-image CVEs (Python 3.11 slim / Node 20 Alpine).
- [ ] `ALLOW_MOCK_AI=false`, optional features (LLM/perception/transcription)
      enabled deliberately with egress rules for their endpoints.
- [ ] Dependency updates: `backend/requirements.txt` is pinned for core
      packages; frontend uses `npm ci` with lockfile. Rebuild + retest on
      updates; CI must stay green.
