# AI Video Director — Export Pipeline & Real Render Progress (Team TC)

## 1. Preset Systems Found

Two preset representations exist in the codebase:

1. **In-Memory & Seed Presets (`backend/app/services/render_presets.py`)**:
   - `EXPORT_PRESETS` dictionary keyed by normalized names: `youtube_1080p`, `youtube_4k`, `instagram_reels`, `tiktok`, `twitter`, and `podcast_audio`.
   - `build_ffmpeg_output_options(preset_name: str)` generates standard FFmpeg CLI flags for resolution, CRF, fps, container, and codecs.
   - `DEFAULT_PRESETS` tuple containing database seed records mapped to `RenderPresetPlatform` (`Preview (Fast)`, `YouTube 1080p`, `YouTube 4K`, `Shorts/Reels 1080x1920`, `TikTok 1080x1920`, `Twitter/X 720p`, `Instagram Feed 1080x1080`, `Generic 1080p`).
   - `ensure_default_render_presets()` populates the database `render_presets` table idempotently.
   - `build_export_ffmpeg_cmd(...)`: Standalone helper building complete FFmpeg commands for the 6 standard export presets with optional subtitle burning and watermark text overlay.

2. **Engine Presets Dataclass (`video_engine/rendering/export.py`)**:
   - `ExportPreset` dataclass with `ExportPlatform` enum (`generic`, `youtube`, `instagram`, `shorts`, `reels`, `tiktok`, `custom`).
   - Contains definitions with resolution, CRF, encoding profile, and level (`to_dict()`).

3. **Database Model (`RenderPreset` in `backend/app/models/render.py`)**:
   - Backed by SQLAlchemy ORM with fields: `id`, `name`, `platform`, `width`, `height`, `fps`, `video_codec`, `video_bitrate`, `crf`, `preset`, `audio_codec`, `audio_bitrate`, `pixel_format`, `container`, `is_default`.

---

## 2. How Render Jobs Work

1. **Job Creation (`backend/app/api/rendering.py`)**:
   - `/projects/{project_id}/timelines/{timeline_id}/preview` creates preview render jobs via `PreviewService.create_preview_job()`.
   - `/projects/{project_id}/timelines/{timeline_id}/export` and `/jobs` create export render jobs via `ExportService.create_export_job()`.
   - The job is persisted in the database as a `RenderJob` with status `QUEUED` and `progress=0`.

2. **Dispatch & Execution**:
   - When `settings.CELERY_ENABLED` is true, jobs are enqueued to Celery background tasks:
     - `app.workers.render_tasks.render_preview_job`
     - `app.workers.render_tasks.render_export_job`
   - In development or fallback mode (`settings.RENDER_SYNC_FALLBACK`), execution runs asynchronously via `asyncio.create_task()`:
     - `PreviewService.execute_preview_render(render_job.id)`
     - `ExportService.execute_export_render(render_job.id)`

3. **Rendering & Compilation**:
   - `TimelineCompiler.compile()` in `video_engine/rendering/timeline_to_ffmpeg.py` resolves clips, builds complex filtergraphs (`filter_complex`), handles multitrack overlays, xfade transitions, zoompan (Ken Burns), colorkey/chromakey, audio mixing, ducking, text layer drawtext burn-in, and normalization.
   - `FFmpegRenderer.render()` in `video_engine/rendering/ffmpeg_renderer.py` spawns FFmpeg via `asyncio.create_subprocess_exec`, monitors stderr line-by-line, throttles progress commits to DB every 2 seconds, and validates the output file with `ffprobe`.

4. **Progress Tracking**:
   - Frontends poll `/projects/{project_id}/renders/{render_job_id}` or `/jobs/{job_id}/progress`, or stream SSE events via `/jobs/{job_id}/progress-stream`.
   - Progress is persisted on `RenderJob.progress` (0–100 integer percentage).

---

## 3. Real Implementation Completed

- **Task 1 — Pipeline Analysis**:
  - Investigated all rendering services, compilers, preset definitions, and execution flows. Documented findings.

- **Task 2 — Real FFmpeg Render Progress Parsing**:
  - Implemented `_FRAME_RE` and `_TIME_RE` regexes and `_parse_progress` in `video_engine/rendering/ffmpeg_renderer.py`.
  - Stderr stream reader processes progress output line-by-line (calculating elapsed seconds from `time=HH:MM:SS.ss` vs total duration).
  - DB updates are throttled to every 2 seconds to avoid database lock contention.
  - Updates `RenderJob.progress = int(min(elapsed / total_duration, 0.99) * 100)` and invokes `await db.commit()`.
  - Added module-level `run_ffmpeg` and `render_timeline` entry points with full progress tracking.
  - Wired `ExportService` and `PreviewService` to pass database session and `RenderJob` references into renderer.

- **Task 3 — drawtext Titles Burn-in in Export**:
  - Updated `TimelineCompiler` in `video_engine/rendering/timeline_to_ffmpeg.py`.
  - Enhanced `compile()` and `_build_filter_complex()` to accept `graphics_layers` (both ORM models and dictionary payloads).
  - Implemented `drawtext` filter generation for `text`, `subtitle`, and `lower_third` layers.
  - Handled normalized (0–1) and absolute coordinate spaces, custom font size, font color, background box, and alpha/opacity.
  - Added Windows Fontconfig fallback to `C:\Windows\Fonts\arial.ttf` to prevent FFmpeg crashes when font files are not explicitly registered.
  - Chained text overlay drawtext filters into the video filter complex stream before final output.

- **Task 4 — Watermark / Subtitle Burn-in in Export Presets**:
  - Implemented `build_export_ffmpeg_cmd(...)` in `backend/app/services/render_presets.py`.
  - Supports 6 export presets: `youtube_1080p`, `youtube_4k`, `instagram_reels`, `tiktok`, `twitter`, `podcast_audio`.
  - Supports optional subtitle burn-in (`subtitles='...'`) and watermark text (`drawtext=...`).
  - Audio-only preset disables video (`-vn`) and encodes MP3 with `libmp3lame`.

- **Task 5 — Verification & Testing**:
  - Tested CLI preset command generator for `youtube_1080p`, `podcast_audio`, and `instagram_reels` with watermark text.
  - Validated syntax with `python -m py_compile` across all modified files.

---

## Current Status: DONE
