# Runbook — AI Video Director

Day-2 operations for the production Compose stack
(`docker-compose.prod.yml`). Architecture: [ARCHITECTURE.md](ARCHITECTURE.md).
Deployment/env reference: [DEPLOYMENT.md](DEPLOYMENT.md). API contract:
[API.md](API.md).

Conventions: commands run from the repo root on the Docker host unless noted.
`$API` means the API base, e.g. `http://127.0.0.1:8000` on the host or your
public HTTPS origin. Authenticated examples assume a Bearer token in `$TOKEN`
(obtained via `POST /api/v1/auth/login`, see API.md §3).

## 1. Service map

| Compose service | Role | Port (host) | Restart |
|---|---|---|---|
| `api` | FastAPI/uvicorn (2 workers); waits for one-shot `migrate` service | 127.0.0.1:8000 | unless-stopped |
| `worker-render` | Celery `render_gpu,rendering`, concurrency 2 | — | always |
| `worker-ai` | Celery `ai_analysis`, concurrency 2 | — | always |
| `worker-maintenance` | Celery `maintenance`, concurrency 1 | — | always |
| `frontend` | Next.js production server | 3000 | always |
| `db` | PostgreSQL 16 + pgvector | not published | always |
| `redis` | Redis 7 (broker/results/JTI denylist) | not published | always |

Volumes: `postgres_data`, `media_data` (`/data/media`, api + all workers),
`backups_data` (`/data/backups`, api only), `hf_cache` (`/data/hf-cache`,
api + workers). **Redis has no volume** — its data does not survive container
recreation.

## 2. Start / stop / restart

```bash
# Start (or apply compose/env changes). Build first after code changes.
docker compose -f docker-compose.prod.yml up -d --build

# Status + health
docker compose -f docker-compose.prod.yml ps

# Stop everything (data volumes are kept)
docker compose -f docker-compose.prod.yml down

# Restart one service (e.g. after rotating SECRET_KEY — restart api AND workers)
docker compose -f docker-compose.prod.yml restart api

# Tail logs (JSON lines on stdout; see §4)
docker compose -f docker-compose.prod.yml logs -f --tail=200 api worker-render
```

Notes:

- `api` waits for healthy `db` + `redis`, then runs migrations, then serves.
  `frontend` waits for healthy `api` (`/api/v1/health/live`).
- Workers do **not** run migrations and do not wait for `api`; they retry the
  broker connection on startup. Starting workers before migrations finish is
  safe for dispatch, but a task that touches a not-yet-migrated table will
  fail — during upgrades, start `db`/`redis`/`api` first, verify readiness,
  then workers (see DEPLOYMENT.md §7).
- Graceful shutdown: `docker compose stop` sends SIGTERM. In-flight FFmpeg
  renders in workers may be killed mid-encode; their `RenderJob` rows stay
  `RUNNING` until the recovery sweep (§6.3). For planned maintenance, stop
  dispatch first (stop `api` or drain by waiting for `job_queue_depth` to
  reach 0), then stop workers.
- `down -v` **deletes all data volumes** (database, media, backups). Never
  use it outside a throwaway environment.

Local (non-Docker) dev equivalents: `uvicorn app.main:app --port 8000` in
`backend/`, `npm run dev` in `frontend/`, workers via
`celery -A app.workers:celery_app worker --queues=render_gpu,rendering`
(run from `backend/` with the same env). The dev compose stack is
`docker/docker-compose.yml`.

## 3. Health checks

| Endpoint | Auth | Semantics | Use for |
|---|---|---|---|
| `GET /api/v1/health/live` | none | Process up; never touches dependencies. Always 200 if serving. | Liveness probe / container healthcheck (already wired in compose + Dockerfile). |
| `GET /api/v1/health/ready` | none | 200 only when DB reachable **and** media storage writable; if `CELERY_ENABLED=true` (prod), also Redis reachable **and** ≥1 Celery worker answers ping. FFmpeg reported, not gating. 503 otherwise, with per-check booleans + detail. | Readiness / load-balancer gate; deploy verification. |
| `GET /api/v1/health` | none | Deep report (DB latency, media-volume disk free/total, FFmpeg, Redis, Celery, render queue depth). **Always 200**; `status` is `healthy`/`degraded` (DB-driven). | Human triage, dashboards. Do not gate traffic on it. |
| `GET /health` (root) | none | Same deep report shape; `degraded` if DB down **or** disk free ≤0.5 GB. Always 200. | Legacy consumers. |
| `GET /api/v1/health/db` | none | 200/503 on DB ping (2 s timeout). | Dependency alerting. |
| `GET /api/v1/health/redis` | none | 200/503 on Redis ping (~0.5 s timeout). | Dependency alerting. |
| `GET /api/v1/health/celery` | none | 200 if a worker replies, or `disabled` when Celery is off (sync-fallback mode is healthy-by-design); 503 if enabled but no worker. | Dependency alerting. |
| `GET /metrics` | none | Prometheus text. Queue depth refreshed from DB at scrape; `job_queue_depth_available 0` means DB read failed (depth unknown, not zero). | Prometheus scrape (restrict at proxy/firewall — see §9). |
| `GET /api/v1/admin/system/metrics` | any user | JSON metrics snapshot (per-process). | Admin console / quick look. |
| `GET /api/v1/admin/system/deployment-check` | any user | `validate_production_config()`: secret strength, debug off, Postgres/Redis/CORS/FFmpeg checks, `production_ready` boolean. | Post-deploy config audit. |
| `GET /api/v1/admin/system/queues` | any user | Queue topology + task routes + `celery_enabled`. | Verify worker wiring. |
| `GET /api/v1/admin/system/stats` | any user | Counts (own projects/jobs/storage; global user count only for superusers). | Sanity check. |

Quick verification after any start/deploy:

```bash
curl -fsS $API/api/v1/health/live
curl -fsS $API/api/v1/health/ready        # expect {"status":"ready",...}
curl -fsS $API/api/v1/health | python3 -m json.tool
curl -fsS $API/metrics | grep -E 'job_queue_depth|http_requests_in_flight'
docker compose -f docker-compose.prod.yml ps   # all healthy/running
```

Caveat: readiness pinging Celery proves *a* worker replied, not that every
queue has a worker. If renders queue but AI jobs stall (or vice versa), check
each worker's logs and queue depth by status; there is no per-queue liveness
endpoint today.

## 4. Logs

- **Location**: container stdout only. There are no application log files to
  rotate inside containers; ship `docker compose logs` output (or the Docker
  logging driver) to your aggregator. Set a Docker log rotation policy on the
  host (`max-size`/`max-file`) — compose does not configure one, and a busy
  API will fill the host disk with JSON logs.
- **Format**: one JSON object per line: `timestamp` (UTC), `level`,
  `logger`, `message`, plus structured fields. Request lines
  (`logger: "api.request"`) carry `request_id`, `method`, `path`, `route`
  (template), `status_code`, `duration_ms`. Probe/scrape paths are excluded
  from access logs and metrics.
- **Correlation**: every response carries `X-Request-ID`; ask users/support
  to quote it, then grep: `docker compose logs api | grep <request_id>`.
  Inbound `X-Request-ID` is honoured if it matches `[A-Za-z0-9._-]{1,64}`,
  otherwise replaced.
- **Alert-ready lines**: `"alert": true` with a stable `event`:
  `http_5xx`, `unhandled_exception`, `dependency_down` (with `dependency`
  field: database/redis/celery/disk/storage), `rate_limited` (warning level).
  Exception records include an `exception` traceback field. Alert on
  `alert == true`, not on message text (§9).
- Worker logs are Celery's standard text logs (`--loglevel=info`), not JSON.
  FFmpeg failures surface in the render job's `error_message` (DB + API) and
  in `worker-render` logs.
- Never log secrets: the codebase avoids connection strings/exception text in
  health payloads and error responses; keep it that way when adding logs.

## 5. Common failures

### 5.1 Database (PostgreSQL) down / unreachable

Symptoms: `/health/ready` 503 with `database: false`; API requests return
`503 {"detail":"Database unavailable. Retry shortly.", ...}` (SQLAlchemy
errors are mapped, no stack trace to clients); `dependency_down` alert logs
with `dependency: "database"`; `job_queue_depth_available 0`.

Checks/actions:

```bash
docker compose -f docker-compose.prod.yml ps db
docker compose -f docker-compose.prod.yml logs --tail=200 db
docker compose -f docker-compose.prod.yml exec db pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"
curl -s $API/api/v1/health/db
```

- If `db` is crash-looping on a full disk, free space first (§5.4) — do not
  delete files inside `postgres_data` by hand.
- Connection exhaustion looks similar: each process pools 10+10 connections
  (2 API workers + 5 worker children ≈ up to ~140). Check
  `SELECT count(*) FROM pg_stat_activity;` and raise `max_connections` or
  add PgBouncer before scaling replicas (ARCHITECTURE.md §5).
- After DB recovery, API/workers reconnect automatically (`pool_pre_ping`,
  recycle 1800 s). Verify readiness, then run the stalled-job sweep (§6.3)
  for jobs that were `RUNNING` during the outage.
- Migration failure on `api` start (container exits before serving): read
  `docker compose logs api`, fix the cause (usually DB credentials/extension
  or a bad revision), and re-run. Do not hand-edit `alembic_version`.

### 5.2 Redis down

Symptoms: `/health/ready` 503 (`redis`/`celery` false) in production;
render dispatch returns `503 Render queue unavailable`
(`RENDER_SYNC_FALLBACK=false`); workers log broker connection retries;
`/health/redis` 503.

Impact beyond queueing: JWT revocation **fails open** — `is_jti_revoked`
returns `False` when Redis is unreachable, so logged-out tokens remain valid
until their 30-minute expiry. There is no process-local copy of other
processes' revocations. Treat a Redis outage as a (bounded) auth-revocation
outage and communicate accordingly.

Actions: restart/repair `redis`, verify `redis-cli ping` via
`docker compose exec redis redis-cli ping`, confirm workers reconnect
(logs + `/health/celery`), then sweep stalled jobs (§6.3). Queued-but-not-
started Celery tasks are **lost** if Redis was recreated without persistence;
their `RenderJob` rows remain `QUEUED` — after the sweep marks stale
`RUNNING` jobs failed, re-dispatch or ask users to retry `QUEUED` jobs that
never started (check `created_at` age vs the outage window).

### 5.3 FFmpeg missing / render failures

Symptoms: `ffmpeg: false` in readiness detail (readiness still 200 — FFmpeg
does not gate); renders fail with job `error_message` mentioning the binary
or encoder; `/api/v1/rendering/capabilities` shows no usable encoder.

The backend image installs FFmpeg; a missing binary means a broken/custom
image or a wrong `FFMPEG_PATH`/`FFPROBE_PATH`. Verify inside the worker:

```bash
docker compose -f docker-compose.prod.yml exec worker-render ffmpeg -version
docker compose -f docker-compose.prod.yml exec worker-render ffprobe -version
curl -s -H "Authorization: Bearer $TOKEN" $API/api/v1/rendering/capabilities
```

Hardware encoders are probed with a real 1-frame encode; `libx264` CPU
fallback is expected on GPU-less hosts and is not an incident. A single
project's render failing while others succeed is usually corrupt/unsupported
source media or a timeline referencing a deleted asset — read the job's
`error_message`, check the asset exists on `media_data`, and retry explicitly
once fixed. Do not enable `RENDER_SYNC_FALLBACK` in production to "fix"
queue problems; it moves renders into the API process.

### 5.4 Disk full (media volume / host)

Symptoms: uploads/renders fail; readiness `storage: false` when the media
root is unwritable; `/health` disk `ok: false` at ≤0.5 GB free on the media
volume (informational in `/api/v1/health`, degrading in root `/health`);
PostgreSQL may refuse writes if the host disk is full.

```bash
df -h
docker system df
docker compose -f docker-compose.prod.yml exec api df -h /data/media /data/backups
curl -s $API/api/v1/health | python3 -m json.tool   # disk free/total on media volume
```

Reclaim in this order: (1) Docker image/build cache and container logs on
the host; (2) orphaned `.uploading` temp files via the recovery sweep
(§6.3, removes >12 h old); (3) old render outputs — `cleanup_old_renders`
deletes completed/failed render files + rows older than N days (default 30)
but is **not scheduled** (no Celery Beat); dispatch it manually from a
worker shell if you accept row deletion:

```bash
docker compose -f docker-compose.prod.yml exec worker-maintenance \
  celery -A app.workers:celery_app call app.workers.render_tasks.cleanup_old_renders --args='[30]'
```

(4) old project backup ZIPs in `backups_data` (operator-managed retention;
there is no automatic pruning and no delete-backup API). Never delete files
under `media_data` that DB rows still reference except through the app —
missing media breaks playback, renders, and backups (backup creation fails
loudly with `500` if an asset file is missing).

### 5.5 API up but frontend errors / CORS / cookies

- `NEXT_PUBLIC_API_URL` is baked at build time; a wrong value needs an image
  rebuild (`up -d --build frontend`), not a restart.
- Login succeeds but subsequent calls 401: check the browser is on the exact
  origin in `BACKEND_CORS_ORIGINS`, the proxy forwards cookies, and
  `ENVIRONMENT=production` + HTTPS (cookies are `Secure` in production, so
  plain-HTTP access will drop them).
- Mutations return `403 CSRF token missing or invalid`: the frontend must
  echo the `csrf_token` cookie as `X-CSRF-Token`; usually a proxy stripping
  cookies/headers or a cross-site deployment. Bearer-token clients are
  unaffected.
- `429 Rate limit exceeded`: 240 req/min per client IP **per API process**.
  Behind a proxy without forwarded-header trust, all users share the proxy's
  bucket — fix proxy/uvicorn `--proxy-headers` configuration deliberately
  (DEPLOYMENT.md §5) rather than raising the limit blindly. Watch
  `http_rate_limited_total` and `rate_limited` log events.

### 5.6 Worker wedged / queue growing

Symptoms: `job_queue_depth{status="queued"}` climbing, jobs stuck `QUEUED`
or `RUNNING`, `/health/celery` 503 or healthy-but-one-queue-stalled.

```bash
docker compose -f docker-compose.prod.yml logs --tail=200 worker-render worker-ai worker-maintenance
docker compose -f docker-compose.prod.yml exec worker-render \
  celery -A app.workers:celery_app inspect active
docker compose -f docker-compose.prod.yml exec worker-render \
  celery -A app.workers:celery_app inspect ping
```

Task limits: soft 6600 s, hard 7200 s; children recycle after 10 tasks. A
single pathological FFmpeg job can occupy a render slot for up to 2 h —
concurrency 2 means two such jobs stall the render queue. Restarting the
worker kills in-flight encodes; sweep afterwards (§6.3). Scale render
throughput with more `worker-render` replicas (mind DB connections and
shared-volume I/O), not by raising prefetch (kept at 1 by design).

### 5.7 Startup config rejection

Production startup refuses: missing/short (<32 chars)/placeholder
`SECRET_KEY`, `DEBUG=true`, wildcard CORS, SQLite `DATABASE_URL`, default
`postgres:postgres` credentials. The container exits with a `ValueError`
naming the rule — fix the env, do not weaken the check. Non-development
environments (including `test`) require explicit `SECRET_KEY` and
`DATABASE_URL`; only `development` gets an ephemeral secret + local SQLite
defaults, which also means dev tokens die on every restart.

## 6. Routine operations

### 6.1 Deploy / upgrade

See DEPLOYMENT.md §7 for the full procedure (backup first, migrations,
readiness gate, rollback notes). There is no automatic rollback: Alembic
downgrades exist per-revision but are not exercised by the deploy path —
restore from backup if a migration corrupts data.

### 6.2 Secret / credential rotation

- `SECRET_KEY`: rotating invalidates **all** JWTs (everyone re-logs in) and
  all outstanding signed media URLs. Restart `api` and all workers with the
  new value in the same window; mixed keys cause intermittent 401s/403s
  across processes.
- DB/Redis credentials: update env + the service, restart dependents.
  `DATABASE_URL` and `DATABASE_URL_SYNC` must stay consistent with
  `POSTGRES_*`.
- LLM/S3 keys: restart `api` + workers after rotation.

### 6.3 Stalled-job recovery sweep

Marks `RenderJob`/`AnalysisJob` rows stuck `RUNNING` past a cutoff
(default 30 min) as `FAILED` with an explanatory `error_message`, and deletes
`.uploading` temp files older than 12 h. Manual only — nothing runs it on a
timer. Run after worker/Redis/DB outages and after force-restarts:

```bash
curl -s -X POST -H "Authorization: Bearer $TOKEN" \
  "$API/api/v1/admin/system/recover?stale_minutes=30"
# → {"status":"ok","recovered_render_jobs":N,"recovered_analysis_jobs":N,
#    "removed_files":N,"freed_bytes":N}
```

`stale_minutes` accepts 1–1440. Do not use a cutoff shorter than your longest
legitimate render, or you will fail healthy jobs. Note the sweep does not
requeue anything; users retry failed renders explicitly. Any authenticated
user can call this endpoint today (see API.md §6) — restrict at the proxy if
that matters for your deployment.

### 6.4 User / admin tasks

There is no user-management CLI or admin UI for creating superusers. Promote
via SQL (operator action, audit it):

```sql
UPDATE users SET is_superuser = true WHERE email = 'ops@example.com';
```

Deactivating a user (`is_active = false`) blocks login and invalidates
existing tokens at the next request (active check is per-request).

## 7. Backup and restore

Two different things — do not confuse them:

### 7.1 Per-project backups (product feature)

```bash
# Create (project owner; also alias POST /admin/system/backup/{project_id})
curl -s -X POST -H "Authorization: Bearer $TOKEN" \
  $API/api/v1/admin/system/projects/$PROJECT_ID/backup
# List
curl -s -H "Authorization: Bearer $TOKEN" \
  $API/api/v1/admin/system/projects/$PROJECT_ID/backups
# Restore into the same project
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"filename":"project_<uuid>_<stamp>.zip"}' \
  $API/api/v1/admin/system/projects/$PROJECT_ID/restore
# Restore a deleted project (owner only; archive must already be in BACKUPS_ROOT)
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"filename":"project_<uuid>_<stamp>.zip"}' \
  $API/api/v1/admin/system/restore
```

Properties: ZIP in `BACKUPS_ROOT` with project-scoped row dump + media bytes
+ SHA-256 `manifest.json`; restore verifies all checksums first, refuses
another user's archive (`403`), inserts missing rows in FK order, and reports
restored/skipped counts. There is **no download or delete endpoint** for
backup ZIPs and no retention policy — operators copy ZIPs off-host and prune
manually. A backup fails (`500`) if any referenced media file is missing on
disk; fix storage before retrying.

### 7.2 Full-system disaster recovery (operator responsibility)

Nothing in the app schedules or performs full backups. The operator must
back up, together and consistently:

1. PostgreSQL: `pg_dump` (client 16 is in the backend image) or volume
   snapshots. Example, credentials via environment, never argv:

   ```bash
   docker compose -f docker-compose.prod.yml exec -T db \
     sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump --no-owner --no-privileges \
       -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > backup-$(date -u +%Y%m%dT%H%M%SZ).sql
   ```

   (`DatabaseBackupManager.dump_full_database_sql()` does the same from
   Python but is not wired to an endpoint/CLI.)
2. `media_data` volume (uploads + renders) — a DB restore without media
   leaves rows pointing at missing files.
3. `backups_data` volume (project ZIPs), and your `.env`/secrets from the
   secret manager. `hf_cache` is re-downloadable; skip it.
4. Redis: not backed up by design (no persistence in compose). Accept loss
   of queued tasks/results/revocations, or add persistence + AUTH yourself.

Restore order: provision host → restore volumes + env → start `db`/`redis`
→ restore SQL dump into a fresh database (pgvector extension is created by
migration `e1a2b3c4d5f6`; a dump taken from a migrated DB already contains
it) → start the stack (`migrate` runs `alembic upgrade head`, a no-op if dump is current)
→ verify `/health/ready` → start workers/frontend → run recovery sweep
(§6.3) → spot-check login, project load, media playback, one render.
Test this restore on a scratch host before you need it; an untested backup
is a hypothesis.

## 8. Known operational limitations

- No Celery Beat: maintenance/recovery/cleanup are manual (§5.4, §6.3).
- Metrics + rate limits + collaboration rooms are per-API-process
  (ARCHITECTURE.md §5). Prometheus must scrape every API replica (or accept
  partial series) and aggregate with `sum by (...)`.
- S3 storage mode does not cover local-path code paths (signed streaming,
  backups, renders); shared filesystem volume is the supported prod model.
- Redis single point of failure for queue + revocation; revocation fails
  open during Redis outage (§5.2).
- WebSocket collaboration does not span API workers/replicas and does not
  check token revocation (API.md §7).
- `/metrics` and `/docs` (Swagger UI) are unauthenticated by default;
  restrict at the reverse proxy in production (§9).
- No built-in alerting, tracing, or log shipping — wire §9 signals into your
  own stack.

## 9. Alert signals (recommended)

No alert rules ship with the repo; these are the signals the code actually
emits. Thresholds are starting points — tune to your traffic.

| Signal | Source | Suggested alert |
|---|---|---|
| Readiness 503 | `GET /api/v1/health/ready` (external probe) | Page if 503 for >2 min. |
| Dependency probe 503 | `/health/db`, `/health/redis`, `/health/celery` | Page on db/redis; ticket→page on celery if queue depth grows. |
| `alert: true` log lines | stdout JSON (`event`: `http_5xx`, `unhandled_exception`, `dependency_down`) | Alert on any `dependency_down`; rate alert on `http_5xx`/`unhandled_exception` (e.g. >1% of requests over 10 min). |
| 5xx ratio | `http_errors_total` / `http_requests_total` (`/metrics`, aggregated across replicas) | >1% for 10 min. |
| Latency | `http_request_duration_seconds` histogram p95 | p95 >2 s for 15 min (excluding render dispatch; renders are async). |
| Queue depth / age | `job_queue_depth{status="queued"\|"running"}` | Queued >0 and rising for 30 min, or running unchanged >2 h (task hard limit). `job_queue_depth_available == 0` = DB problem, alert as DB. |
| Rate limiting | `http_rate_limited_total`, `rate_limited` logs | Sustained increase — abuse or proxy bucket-sharing (§5.5). |
| Disk | `/api/v1/health` disk fields / host monitoring | Warn <20% free on media volume, page <10% or <5 GB. The app's own `ok` threshold (0.5 GB) is far too late to alert on. |
| Container restarts / OOM | Docker/host monitoring | Any `api`/`db` restart loop; worker OOM kills (FFmpeg memory). |
| Backup freshness | Your backup job (§7.2) | Page if last successful full backup >26 h old. Project ZIPs are user-triggered; do not alert on them. |
| Cert expiry | Reverse proxy | Standard 14-day warning. |

Security note for scrapers: `/metrics` exposes route templates, counts, and
queue depth without auth. Keep it reachable only from your monitoring
network/proxy rules; same for `/docs` and `/openapi.json`.
