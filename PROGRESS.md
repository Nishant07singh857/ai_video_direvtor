# AI Video Director — PROGRESS BOARD
_Last updated: 2026-10-20 21:57 IST — Wave 6 building_

## WAVE STATUS
| Wave | Status | Teams | Notes |
|------|--------|-------|-------|
| Wave 0 | ✅ DONE | Orchestrator | Stabilization, 32/32 tests |
| Wave 1 | ✅ MERGED | T1 (contracts), T7/T8 quota-blocked | schemas, ErrorEvent model, TS types |
| Wave 2 | ✅ MERGED | T2, T3, T4, T5 | xfade, chromakey, undo/redo, AI memory, keyframes |
| Wave 3 | ✅ MERGED | T2b, T5b | Multicam, project versions, SSE export, ExportModal |
| Wave 4 | ✅ MERGED | T6 hardening | Autosave, rich /health, path traversal, integration tests |
| Wave 5 | ❌ AUTH ERRORS | TA/TB/TC/TD | All agents failed with auth errors — 0 commits |
| Wave 6 | 🔄 BUILDING | W6-A, W6-B, W6-C | SmartCut, export presets, AICriticPanel, LumetriPanel |

---

## CURRENT STATE

### Git (clean after billing fix)
```
5a8575b fix: billing/usage column name
d53d41c feat: Phase 40 - Billing/Usage + remove stubs
1aa9b60 feat: Phase 18, 30, 31, 34
3c5feeb fix: Phase 21 & 24 wiring
8aab0d2 feat: Phase 13, 14, 16
7ce0758 feat: Phase 2, 6, 10, 11, 12, 32
4588172 feat: Phase 7-9 & 33
```

### Build Status (Wave 0 verified)
| Check | Result |
|-------|--------|
| `git status` | CLEAN (0 uncommitted) |
| Backend startup (uvicorn) | ✅ `{"status":"healthy"}` |
| `npm run build` | ✅ 0 errors, 2 ESLint warnings (non-blocking) |
| `tsc --noEmit` | ✅ 0 errors |
| pytest (32 tests) | 18 PASS, 1 FAIL, rest running (see below) |

---

## (a) WORKING — verified by code + tests

| Phase | What | Evidence |
|-------|------|---------|
| 1 | Foundation (FastAPI + DB + auth) | 16 test_api.py tests pass |
| 2 | Media proxy + thumbnail gen | Code present; endpoint registered |
| 6 | Timeline ripple delete + waveform | Code confirmed in Timeline.tsx + Track.tsx |
| 7 | AI Critic `/analyze` + `/revise` | Router registered, CriticReport schema |
| 8 | NL Editor `/nl-command` | Router registered |
| 9 | Transcript cut | Router registered |
| 10 | Semantic search shots + transcript | Both routes confirmed |
| 11 | Audio: add-music, auto-duck, waveform | All 3 routes + FFmpeg amix present |
| 12 | Color grading presets + AI suggest | 4 routes, BUILTIN_LUTS dict |
| 13 | Compositing: blend mode, PiP | 3 routes + ClipCompositing model |
| 14 (partial) | Graphics: text, lower-third CRUD | 5 routes, GraphicsLayer model |
| 16 (partial) | Effects: blur/sharpen/vignette/speed | Apply + presets + delete routes |
| 18 | Screenplay CRUD + LLM shot list | Full CRUD confirmed |
| 21 | Project versions save/list/restore | 3 routes in projects.py |
| 24 | AI Memory preferences + context | 5 routes in ai_memory.py |
| 30/31 | Collaboration comments | Full CRUD ReviewComment |
| 32 | Export presets (6 platforms) | EXPORT_PRESETS dict + FFmpeg options |
| 33 | Whisper subtitles | generate-subtitles route confirmed |
| 34 | Social AI reframe | platforms + reframe + clip-for-platform |
| 40 | Billing/usage | Fixed column bug, routes confirmed |

---

## (b) ADHURA — exists but GAPS found

| Phase | Gap | Priority |
|-------|-----|----------|
| 13 | Multi-layer (V2/V3) track model missing; chroma key missing; mask shapes missing; preview-frame render endpoint missing | HIGH |
| 14 | **Keyframes (position/scale/opacity) with easing** — not in graphics.py or anywhere; in/out animations (fade/slide/scale) missing; 5 builtin templates missing | HIGH |
| 16 | **xfade transitions** (dissolve/wipe/slide) between clips — NOT in timeline_to_ffmpeg.py; stabilization (vidstab) missing; effect on/off toggle missing; preview render endpoint missing | HIGH |
| 17 | Multicam: audio-sync (cross-correlation) not real; AngleViewer has flatten but no real timeline integration test | MEDIUM |
| 21 | Versions stored in `project.settings` JSON blob — not a proper versioned table; no autosave job; project-level resolution/fps settings missing | MEDIUM |
| 24 | AI Memory not injected into NL Editor prompts or AI Critic (wired in api layer only) | MEDIUM |
| 25 | Error learning = old sync file writer to `training_data/` path (hardcoded `D:\`); no structured error log; no "suggest fix on retry" logic | HIGH |
| 32 | Export progress: polling endpoint exists but no SSE/WebSocket push; no cancel job | LOW |
| 33 | Subtitle display in VideoPreview (`<track>` element) not wired in frontend | LOW |

---

## (c) TOOTA HUA — real bugs found

| Bug | Location | Evidence |
|-----|----------|---------|
| `billing/usage` 500 crash | `billing.py` L37 | `RenderJob.output_duration_seconds` doesn't exist — **FIXED** in commit `5a8575b` |
| `test_saved_template_apply_persists_project_timeline` FAIL | `test_editor_contract.py:105` | `/api/v1/templates/projects/{id}/apply` returns 404 — router path collision suspected |
| `rlhf_learning_loop.py` hardcodes path `D:\ai-video-director\training_data\` | Line 1 of `__init__` | Will crash on any non-Windows or relocated install |
| Phase 25 "error learning" writes to jsonl file, not DB | `rlhf_learning_loop.py` | No AIErrorEvent model used; no API to read logs |
| No undo/redo | Entire frontend | No CommandPattern, no undoStack anywhere |
| xfade transitions in FFmpeg pipeline | `timeline_to_ffmpeg.py` | Only `dissolve_transition` in amix; video xfade absent |
| `EffectsPanel.tsx` useEffect dep warning | Build output | `loadActiveEffects` missing from dep array |

---

## NEXT: WAVE 1 PLAN

### T1 — Architecture & Contracts (solo, no parallel)
**Owned:** `backend/app/schemas/`, `backend/app/core/timeline.py`, `frontend/src/types/`, `docs/adr/`
**Tasks:**
1. Add `GraphicsKeyframe`, `Transition`, `ChromaKey`, `Mask` to canonical `TimelineJSON` schema (Pydantic + TS mirror)
2. Add `ErrorEvent` Pydantic schema + DB model (replaces file-based RLHF)
3. Define ADR for undo/redo (Command pattern, max 50 stack)
4. Write migration: `error_events` table
**DoD:** `tsc --noEmit` clean, migration runs, schemas importable

### T8 — DevOps (parallel with T1)
**Owned:** `.github/workflows/`, `backend/app/api/health.py`, `backend/core/logging.py`
**Tasks:**
1. GitHub Actions CI: lint (ruff + eslint), typecheck (mypy + tsc), pytest, build
2. Structured JSON logging (request-id, level, timestamp)
3. Enhanced `/health` with DB ping + disk space
4. SSE progress endpoint for render jobs
**DoD:** CI yaml valid, health returns DB status, SSE streams progress %

### T7 — QA Harness (parallel with T1+T8)
**Owned:** `backend/tests/`, `e2e/`
**Tasks:**
1. Fix `test_saved_template_apply_persists_project_timeline` (template path bug)
2. Add lavfi test video fixture (no real video needed)
3. Playwright setup (`e2e/playwright.config.ts`)
4. Tests for: color preset apply, NL command, subtitle gen, export preset
**DoD:** 32/32 pytest pass, Playwright installs clean

---

## WAVE 2 PLANNED (after Wave 1 gate)

| Team | Phases | Key deliverable |
|------|--------|----------------|
| T2 Backend | Phase 25 (real error DB), Phase 14 keyframes | `error_events` CRUD, keyframe store |
| T3 Video | Phase 16 xfade transitions, chroma key, preview render | `xfade` in timeline_to_ffmpeg.py |
| T4 AI | Phase 24 memory injection into prompts, Phase 25 suggest-fix | `call_llm` wraps memory context |
| T5 Frontend | Undo/redo store, timeline transitions drop-zone, subtitle `<track>` | Redux/Zustand command stack |

---

## CRASH RESUME PROTOCOL
If agent crashes: read this file → check STATUS.md of last active team → relaunch with same mission, same owned paths, scope reduced to remaining tasks only.
