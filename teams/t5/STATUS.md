# Team 5 (Frontend NLE & Timeline) - Status

## Current Status: DONE
- **Branch:** `team/t5-frontend`
- **Worktree:** `d:\wt-t5`

---

## Tasks Progress

### Task 1: Undo/Redo Command Pattern Store
- **Status:** COMPLETED
- **Details:**
  - Implemented `undoRedoStore.ts` using Zustand with bounded 50-step command history stack (`past`, `future`, `canUndo`, `canRedo`, `executeCommand`, `undo`, `redo`, `clear`).
  - Implemented `timelineStore.ts` wrapping clip operations (`addClip`, `removeClip`, `updateClip`, `moveClip`) with reversible commands.
  - Implemented `useKeyboardShortcuts.ts` providing global `Ctrl+Z` (Undo) and `Ctrl+Shift+Z` / `Ctrl+Y` (Redo) with form input isolation.
  - Verified with `npx tsc --noEmit` (0 errors).

### Task 2: Transition Drop-Zone in Timeline
- **Status:** COMPLETED
- **Details:**
  - Created `TransitionPicker.tsx` component supporting Fade, Dissolve, Wipe Left/Right, Slide Left/Right with duration presets (0.5s, 1.0s, 1.5s, 2.0s).
  - Extended `ClipData` in `Clip.tsx` to support `transition` configuration.
  - Added visual drop-zone between adjacent clips on video tracks in `Track.tsx` with transition badges and hoverable `+` trigger.
  - Wired transition selection and application in `Timeline.tsx` with undoable command execution.
  - Added `addTransition` to `effectsApi` in `frontend/src/lib/api.ts`.
  - Verified with `npx tsc --noEmit` (0 errors).

### Task 3: Subtitle Track Display in VideoPreview
- **Status:** COMPLETED
- **Details:**
  - Extended `VideoPreviewProps` with optional `mediaId` prop.
  - Implemented automatic fetch and format conversion (`srtToWebVtt`) from `/api/v1/analysis/subtitles/{media_id}`.
  - Added HTML5 `<track>` element dynamically linked to converted WebVTT blob URL with mode synchronization.
  - Added "Generate Subtitles" button with loading indicator triggering `/api/v1/analysis/generate-subtitles/{media_id}`.
  - Added "CC ON/OFF" toggle when subtitles are present and inline error notifications.
  - Verified with `npx tsc --noEmit` (0 errors).

### Task 4: NL Command Bar Wiring
- **Status:** COMPLETED
- **Details:**
  - Updated `NLCommandBar.tsx` wired to real `/api/v1/editing/nl-command` endpoint via `editingApi.nlCommand`.
  - Wired global `Ctrl+Space` shortcut (and floating quick action button) with auto-focus.
  - Set exact placeholder: `Try: 'Make first 20 seconds faster' or 'Add crossfade between clips 1 and 2'`.
  - Added AI explanation display, operations list, and JSON patch diff display.
  - Implemented confirm/cancel controls with `onTimelineRefresh` invocation to immediately update the editor.
  - Integrated loading spinners on execution and confirmation.
  - Implemented error alert with interactive Retry button.
  - Mounted `<NLCommandBar />` into the project editor workspace (`frontend/src/app/projects/[id]/page.tsx`).
  - Verified with `npx tsc --noEmit` (0 errors).
