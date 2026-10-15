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
- **Status:** IN_PROGRESS
- **Details:** Adding `/preview-frame/{timeline_id}` GET endpoint in `backend/app/api/compositing.py` returning JPEG `StreamingResponse`.

### Task 4: Effect on/off Toggle + Effect Preview Render
- **Status:** NOT_STARTED
- **Details:** Adding `PATCH /api/v1/effects/{effect_id}/toggle` and `GET /api/v1/effects/preview-frame/{clip_id}` in `backend/app/api/effects.py` with `effects_to_ffmpeg_filters` mapping.

### Task 5: Multi-Layer V1/V2/V3 Track Overlay in Timeline-to-FFmpeg
- **Status:** NOT_STARTED
- **Details:** Implementing `build_multitrack_overlay(tracks)` in `timeline_to_ffmpeg.py` with opacity and `between(t, start, end)` overlay chains.

---

## Verification
- `test_phases_13_14_16.py`: 6 passed
- `apply_xfade_transitions` assertion tests: PASSED
- `build_chromakey_filter` assertion tests: PASSED
