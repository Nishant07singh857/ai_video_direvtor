# ADR 001: Undo/Redo Command Pattern for Timeline Editing

## Status
Accepted

## Date
2026-10-14

## Context
Timeline manipulation in the AI Video Director platform involves rich, multi-layered operations:
- Moving and re-ordering clips across tracks
- Trimming and splitting video/audio assets
- Adding/updating transitions (crossfade, dissolve, wipes)
- Keyframing transform parameters (x, y, scale, opacity, rotation)
- Configuring compositing parameters (chroma keying, masks, blend modes)

Without a unified undo/redo architecture, edits are destructive or require manual recovery. While the backend tracks `edit_operations` for persistence, the frontend requires immediate, zero-latency feedback so editors can undo mistakes or compare variations instantly.

## Decision
We adopt the **Command Pattern** for client-side timeline state management, backed by a bounded undo/redo history stack inside a Zustand slice.

### Core Architecture
1. **Command Structure:**
   Every user action on the timeline produces an `UndoableCommand` object:
   ```typescript
   export interface UndoableCommand {
     id: string;
     description: string;
     apply: () => void | Promise<void>;
     undo: () => void | Promise<void>;
   }
   ```

2. **Zustand State Slice:**
   The history state is maintained within the editor store:
   ```typescript
   interface HistorySlice {
     commands: UndoableCommand[];
     cursor: number; // Index of the currently applied command (-1 when empty)
     maxHistory: number; // 50
     executeCommand: (command: UndoableCommand) => void;
     undo: () => void;
     redo: () => void;
     canUndo: () => boolean;
     canRedo: () => boolean;
   }
   ```

3. **History Bounds:**
   - The stack is capped at a maximum of **50 steps** (`maxHistory = 50`).
   - When new commands are pushed beyond 50 steps, the oldest command is dropped from the beginning of the array.
   - If a new command is executed while `cursor < commands.length - 1` (after one or more undos), all subsequent redo history is pruned to establish a new history branch.

4. **Keyboard Shortcuts:**
   - **Undo:** `Ctrl+Z` (or `Cmd+Z` on macOS)
   - **Redo:** `Ctrl+Shift+Z` (or `Cmd+Shift+Z` on macOS / `Ctrl+Y` on Windows)

## Rationale & Benefits
- **Non-Destructive Editing:** All user operations can be safely reversed. Users can test complex multi-track compositing or keyframing experiments without fear of irremediable state corruption.
- **Predictable Memory Footprint:** Capping the history stack at 50 commands guarantees that long editing sessions do not leak memory via retained state closures.
- **Decoupled Business Logic:** Each command encapsulates both its forward application logic and inverse rollback delta, keeping timeline components decoupled from low-level state mutations.
- **Standard NLE Expectations:** Conforms to user muscle memory from professional video editing suites (Premiere Pro, DaVinci Resolve, Final Cut Pro).

## Consequences & Mitigations
- **Delta Capture:** Commands must record only the minimal delta or snapshot required to invert the operation, avoiding stale reference issues.
- **Backend Sync:** Backend `edit_operations` persistence should debounce or synchronize against finalized timeline states rather than syncing intermediate micro-redos, avoiding extraneous network load.
