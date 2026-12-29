> **HISTORICAL COUNTS:** table/revision/route numbers in this report
> are as of its writing and are superseded (2026-12-29: 59 tables,
> 16 Alembic revisions, 337 routes, 196 catalog templates).
> Current truth: README.md + CI-asserted counts.

# AI Video Director — Remediation & Audit Status

> Authoritative remediation tracker covering P0 Security/Auth/Dispatch/Frontend honesty blockers, P1 AI honesty, P2 Video Engine/Auth hardening, and P3 Deployment/Schema/E2E verification.
>
> **Important Verification Boundary:** All FastAPI unit/integration tests, real FFmpeg/FFprobe rendering E2E tests, Alembic offline SQL/SQLite schema drift checks, Next.js TypeScript/production builds, and live Chromium Playwright E2E runs were executed on the local Windows host. Live `docker compose up`, external PostgreSQL (`psql`/`pg_dump`), Redis multi-node clustering, S3 storage, CUDA NVENC hardware transcode, and external LLM API calls could not be executed locally because `docker`, `psql`, `pg_dump`, `redis-server`, and CUDA hardware are absent on the host.

---

## Completed Remediation Summary (P0 – P3)

### P0 — Blockers & Auth/Security/Dispatch Integrity
- **P0.1 Real Auth, Cookie + CSRF, JTI Revocation (`backend/app/api/auth.py`, `core/security.py`, `core/dependencies.py`, `main.py`, `api/projects.py`):** Implemented `/api/v1/auth/register`, `/login`, `/logout`, `/me`; `HttpOnly`/`SameSite=Lax`/`Path=/` `access_token` cookies plus double-submit `csrf_token` validation on cookie mutations; JWT `jti` revocation denylist (`Redis` + process-local fallback); `PATCH /api/v1/projects/{project_id}/versions/{version_id}`; and zero `localStorage` access token storage on the frontend (`frontend/src/lib/api.ts`).
- **P0.2 Private Media Delivery (`backend/app/main.py`, `api/media.py`, `core/backup.py`):** Removed public `StaticFiles` `/media` mount; enforced ownership + HMAC-signed expiring URLs (`/media/{id}/signed-url`, `/media/{id}/signed`); moved backups outside `MEDIA_STORAGE_ROOT` to `BACKUPS_ROOT`.
- **P0.3 Real Backup & Restore (`backend/app/core/backup.py`, `api/admin.py`):** Implemented ZIP project backups containing a project-scoped row dump (never a whole-database dump), project media bytes, and SHA-256 `manifest.json` integrity validation; restore applies the scoped rows (Gap 2, 2026-12-16).
- **P0.4 Config & Deployment Hardening (`core/config.py`, `.env.example`, `docker-compose.prod.yml`, `docker/Dockerfile.backend`, `README.md`):** Startup rejects missing/`<32`-char/placeholder `SECRET_KEY`, `postgres:postgres@`, SQLite in production, and wildcard CORS (`validate_production_config()`). Added unified `media_data` volume topology, non-root container user, Postgres version alignment, and `.env.example`.
- **P0.5 Render Job Dispatch (`backend/app/api/rendering.py`):** Wired `POST /api/v1/rendering/jobs` to dispatch to Celery `render_export_job.delay()` (or explicit dev `RENDER_SYNC_FALLBACK`); secured `progress-stream` behind `get_current_user` + project ownership with real frame/ETA computation; fixed SQLAlchemy post-rollback `MissingGreenlet` bugs in `preview_service.py` and `export_service.py`.
- **P0.6 Frontend Honesty Fixes (`NLCommandBar.tsx`, `TransitionPicker.tsx`, `HistoryPanel.tsx`, `EssentialGraphicsPanel.tsx`, `TranscriptPanel.tsx`, `ColorWheels.tsx`, `LumetriPanel.tsx`, `AudioMixer.tsx`, `Track.tsx`, `AICriticPanel.tsx`, `VideoPreview.tsx`):** Removed `.catch()` fake-success fallbacks, fake "Cut locally applied" states, synthetic sine-wave fallback waveforms, auto-PATCH on AudioMixer mount, hardcoded score fallbacks, and offline Google Font fetch.

### P1 — AI Honesty
- Fixed `sequence_planner.py` (`select` import, removed `...` stubs).
- Replaced fabricated defaults and silent synthetic baselines in `story_ranker.py`, `shot_ranker.py`, `knowledge_graph.py` (removed synthetic keyframe `ENTITY` nodes), `swarm_orchestrator.py`, `ai_critic.py`, `cinematic_reasoning.py`, `ai_memory.py`, `model_training.py`, `ai_provider.py`, `rlhf.py`, `ai_director.py`, `styles.py`, `video_cloner.py`, and `social_ai.py`.
- Deleted ungrounded fake `auto_director.py` (API route + service) and unmounted it from `backend/app/main.py`.

### P2 — Video Engine, Single Source of Truth & Route Authorization
- Enforced `get_current_user` + project ownership across all non-public routes in `audio_engine.py` (also deduplicated `/audio/*` mounts and removed synthetic waveform fallback), `graphics.py`, `compositing.py`, `compositing_service.py`, `effects.py`, `multicam.py`, `smart_cut.py`, `search.py` (removed `get_optional_user` & `similarity=1.0`, escaped `LIKE` patterns), `image_editing.py`, `interchange.py`, `media_management.py`, `social_ai.py`, `templates.py`, `editing.py`, `thumbnail.py`, and `audio_mixer.py`.
- Enforced strict `LocalStorageService.root` / `MEDIA_STORAGE_ROOT` path containment across `media_resolver.py`, `thumbnail.py`, `audio_mixer.py`, `compositing.py`, `effects.py`, and `multicam_service.py`.
- Removed fake 1280x720 black-frame preview generation and `timelines[0]` fallbacks in `compositing.py`, `compositing_service.py`, and `effects.py`.
- Replaced fake modulo multicam offset in `multicam_service.py` with FFmpeg 8kHz mono PCM decode + NumPy FFT cross-correlation (`_fft_lag_seconds`).
- Implemented real snapshot undo (`__before_timeline` capture + restore + `RenderCache` invalidation) in `editing.py`.
- Unified export presets around canonical `EXPORT_PRESETS` (`render_presets.py`, `export_presets_service.py`, `batch_export_service.py`, `video_engine/rendering/export.py`), connected `color_grading` + `color_wheels` (`eq` + `colorbalance`) into `TimelineCompiler` (`timeline_to_ffmpeg.py`), escaped `subtitles`/`drawtext` inputs, and verified non-empty output in `ffmpeg_renderer.py`.

### P3 — Schema Parity, Cleanup, CI & End-to-End Verification
- Removed committed `.egg-info` directories from git and added `*.egg-info/` to `.gitignore`.
- Added Alembic migration `c1f2e3a4b5d6_sync_video_shots_columns.py` (54 ORM tables). CORRECTION 2026-12-16: the earlier zero-drift claim was false — `render_jobs.duration` was Integer in migrations vs Float in the model, two revisions built DDL from live metadata, and no pgvector extension existed. Fixed by Gap 2/6 revisions e1a2b3c4d5f6 + d3f4a5b6c7e8 and freezing 9d5f4f5c3a21/b4c8e91a2d3f to explicit DDL; live `alembic check` proof is the CI backend-postgres job (no Docker/Postgres on dev host).
- Updated `.github/workflows/ci.yml` to run Alembic SQL check, backend pytest suite, TypeScript check, Next.js build, and Playwright E2E.
- Expanded `frontend/e2e/editor.spec.ts` to 5 Playwright Chrome E2E tests covering anonymous guards and the full authenticated UI -> FFmpeg preview render workflow.

---

## Deleted Dead / Mock Modules & Docs
The following dead, duplicate, or ungrounded files were deleted from the repository:
- `video_engine/ingestion/link_extractor.py` & `backend/app/api/link_extractor.py`
- `backend/app/api/project_management.py` & `backend/app/services/project_management_service.py`
- `backend/app/api/auto_director.py` & `backend/app/services/auto_director.py`
- `video_engine/audio/engine.py`
- `backend/app/services/storage/retention_policy.py`
- `backend/app/services/storage/gdrive_storage.py`
- `backend/app/services/thumbnail.py` (duplicate unused helper; canonical module is `thumbnail_service.py`)
- Dishonest status/marketing markdown files: `INVINCIBLE_README.md`, `INDUSTRY_README.md`, `BETA_LAUNCH_GO_NO_GO.md`, `AGENCY_SEAL_OF_APPROVAL.md`

---

## Remaining Host / External Environment Gaps
- **Docker Compose / PostgreSQL / Redis live stack:** `docker`, `psql`, `pg_dump`, and `redis-server` are not installed on the local Windows environment, so `docker compose -f docker-compose.prod.yml config`, live Postgres migrations/backups via `pg_dump`, Celery worker container dispatch, and Redis multi-worker JTI revocation remain verified only via SQLite/local code paths and static inspection.
- **Cloud Object Storage (`S3`) & External LLM Providers:** Tested against local storage and offline deterministic fallbacks; live AWS S3 and external OpenAI-compatible LLM endpoints were not exercised.
- **Hardware GPU Encoding:** Runtime probe & software fallback tested with local FFmpeg; CUDA `h264_nvenc` requires an NVIDIA GPU host.
