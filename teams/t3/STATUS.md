# Team 3 (Video Engine & FFmpeg) - Status

## Current Status: IN_PROGRESS
- **Branch:** `team/t3-video`
- **Worktree:** `d:\wt-t3`

---

## Tasks Progress

### Task 1: xfade Transitions in Timeline-to-FFmpeg
- **Status:** COMPLETED
- **Details:**
  - Implemented `apply_xfade_transitions(clips, transitions)` helper supporting `fade`, `dissolve`, `wipe_left` (`wipeleft`), `wipe_right` (`wiperight`), `slide_left` (`slideleft`), and `slide_right` (`slideright`).
  - Added cumulative offset calculation (`<clip1_end - trans_dur>`) and chained `[v01]`, `[v02]`, ... output filter labels.
  - Added `apply_xfade_transitions` method on `TimelineCompiler`.
  - Integrated xfade transitions into `_build_filter_complex()` when adjacent clips on base track contain transitions.
  - Verified with py_compile and unit assertion tests.

### Task 2: Chroma Key (Green Screen) FFmpeg Filter
- **Status:** COMPLETED
- **Details:**
  - Implemented `build_chromakey_filter(clip, chroma_settings)` supporting hex colors (`#00FF00` -> `0x00FF00`), similarity, and blend.
  - Supports both `colorkey` and `chromakey` filter specifications.
  - Added `build_chromakey_filter` method to `TimelineCompiler`.
  - Updated `_EFFECT_MAP["CHROMA_KEY"]` and `_build_filter_complex()` to apply chroma key filter to clips with `chroma_key`, `chromakey`, or `chroma_key_color`.
  - Verified with py_compile and unit tests.

### Task 3: Preview Frame Render Endpoint
- **Status:** COMPLETED
- **Details:**
  - Added `POST /api/v1/compositing/chroma-key` accepting `ChromaKeyRequest` (clip_id, color, similarity, blend), updating `ClipCompositing` and syncing to `timeline_json`.
  - Added `GET /api/v1/compositing/preview-frame/{timeline_id}?time_seconds=0.0` retrieving timeline from DB, rendering 1 JPEG frame via FFmpeg subprocess (with chroma key / effects if media exists, or clean fallback color frame), returning `StreamingResponse(io.BytesIO(frame_bytes), media_type="image/jpeg")`.
  - Verified with py_compile and pytest async client endpoint tests.

### Task 4: Effect on/off Toggle + Effect Preview Render
- **Status:** COMPLETED
- **Details:**
  - Implemented `effects_to_ffmpeg_filters(effects: list) -> str` supporting `blur`, `sharpen`, `vignette`, `film_grain`, `brightness`, `contrast`, `glow`, and `speed_ramp`. Excludes any effect where `enabled` is False.
  - Added `enabled` field to `_effect_to_dict`.
  - Added `PATCH /api/v1/effects/{effect_id}/toggle` to flip `parameters["enabled"]`, flag modified, sync state to `timeline_json` clip effects, and commit to DB.
  - Added `GET /api/v1/effects/preview-frame/{clip_id}?time_seconds=0.0` rendering 1 JPEG preview frame of the clip with all enabled effects applied via FFmpeg (or black color fallback).
  - Updated `_EFFECT_MAP` in `timeline_to_ffmpeg.py` with `BRIGHTNESS` and `CONTRAST` filters, and updated `_build_clip_effects` to skip effects where `enabled` is False.
  - Verified with py_compile and pytest async client endpoint tests.

### Task 5: Multi-Layer V1/V2/V3 Track Overlay in Timeline-to-FFmpeg
- **Status:** NOT_STARTED
- **Details:** Implementing `build_multitrack_overlay(tracks)` in `timeline_to_ffmpeg.py` with opacity and `between(t, start, end)` overlay chains.

---

## Verification
- `test_phases_13_14_16.py`: 8 passed
- `apply_xfade_transitions` assertion tests: PASSED
- `build_chromakey_filter` assertion tests: PASSED
- `effects_to_ffmpeg_filters` assertion tests: PASSED
