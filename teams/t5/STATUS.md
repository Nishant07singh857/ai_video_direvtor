# Team 5 (Frontend NLE & Timeline) - Status

## Current Status: IN PROGRESS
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
- **Status:** IN PROGRESS
- **Details:**
  - Integrating drop-zone between adjacent clips in `Timeline.tsx`.
  - Creating `TransitionPicker` popover with transition types and duration.
  - Adding `addTransition` API function in `frontend/src/lib/api.ts`.

### Task 3: Subtitle Track Display in VideoPreview
- **Status:** PENDING
- **Details:**
  - Adding subtitle `<track>` in `VideoPreview.tsx`.
  - Adding Generate Subtitles button with loading state.
  - Adding `generateSubtitles` and `getSubtitles` to `api.ts`.

### Task 4: NL Command Bar Wiring
- **Status:** PENDING
- **Details:**
  - Verifying `NLCommandBar.tsx` full functionality (Ctrl+Space, proposed changes diff, confirm/cancel, retry).
  - Adding `nlCommand` API function to `api.ts`.
  - Ensuring `NLCommandBar` is mounted in editor workspace.
