# Upload performance, resumable upload, restart recovery

Fixes for the 2026-12-23 drive-video test kamiyan: 41 files / 2.8 GB took
~25 min to become ready on a 1.5-CPU box, and a server restart left
2 PROCESSING + 13 UPLOADED media stuck forever (delete + re-upload was the
only way out).

## Processing pipeline (`backend/app/services/media_pipeline.py`)

One entry point for all post-upload work, used by the upload API, chunked
upload completion, the retry endpoint and startup recovery:

- Bounded concurrency: analysis `MEDIA_ANALYSIS_CONCURRENCY` (default 2),
  proxy encode `MEDIA_PROXY_CONCURRENCY` (default 2), thumbnails separate
  bound (4) so posters never queue behind proxy encodes. Queued work is
  never silently dropped (the old code dropped proxy/thumbnail jobs once
  50 were pending).
- Dedupe: a media id already queued/running is not queued again.
- Analysis runs as a dependency DAG: shot detection ∥ audio analysis, then
  keyframes ∥ scenes ∥ speech. Keyframe grabs within a media run with
  `MEDIA_KEYFRAME_CONCURRENCY` (default 4).
- Proxy: `MEDIA_PROXY_PRESET` (default `veryfast`, ~1.3x faster than `fast`
  at same CRF), aspect-preserving `scale=1280:-2`, skip-if-exists, written
  to a temp sibling and atomically renamed (a restart mid-encode can no
  longer leave a partial file that looks ready). Thumbnail: 640px wide,
  skip-if-exists, atomic.
- Upload streaming chunk raised 64 KB -> 1 MB.

Honest limit: on a CPU-bound box concurrency does not create CPU. Benchmark
(12 x 8 s 720p clips, this machine): sequential 75.1 s, bounded-parallel
47.2 s (1.6x). Tuning analysis/proxy bounds (2,1)/(3,1) measured within
noise of (2,2); raise them on bigger machines. Shot-detection downscaling
was benchmarked and rejected (decode-bound: 0.71x on easy footage, 1.02x
on hard footage).

## Restart recovery

On boot (`MEDIA_RECOVERY_ON_STARTUP`, default true) the app requeues media
left `UPLOADING`/`UPLOADED`/`PROCESSING` whose source file is on disk,
marks file-missing media `FAILED` with a re-upload message, regenerates
missing proxies/thumbnails for READY videos (capped), and cleans orphaned
`.uploading` temp files older than 12 h. Analysis re-runs are idempotent
(handlers replace prior shots/keyframes/scenes/transcripts/jobs), and
enqueue dedupe makes repeated recovery passes no-ops.

Manual recovery without restart: `POST /api/v1/media/{id}/retry-processing`.

## Status API

- `GET /api/v1/media/{id}/processing-status` — status, progress_percent
  (from analysis jobs), per-job state, proxy/thumbnail readiness.
- `GET /api/v1/projects/{id}/media/processing-status` — one poll for a
  whole batch: counts by status + queue depth + per-media status.

## Resumable chunked upload

For large files / flaky connections (local storage only; S3 deployments
should use S3 multipart, not implemented here):

1. `POST /api/v1/projects/{id}/media/uploads`
   `{filename, content_type, total_size}` -> `{upload_id, chunk_size, ...}`
2. `PUT /api/v1/projects/{id}/media/uploads/{upload_id}/chunk?offset=N`
   raw bytes. Only the next expected offset extends the file; duplicate or
   overlapping retries are trimmed and acknowledged; a gap returns
   `409` with the authoritative `received_bytes`.
3. `GET /api/v1/projects/{id}/media/uploads/{upload_id}` — resume
   discovery. State is the `.part` file + sidecar JSON on disk, so it
   survives server restarts.
4. `POST .../complete` `{checksum?}` — verifies size (+ sha256 if given),
   atomically publishes, creates the media asset, queues processing.
   Completing twice returns the same media asset.
5. `DELETE .../uploads/{upload_id}` — abort and clean up.

Recommended chunk size 8 MB (server cap 64 MB per chunk).
