import { create } from 'zustand';

export interface Command {
  id: string;
  description: string;
  timestamp: number;
  execute: () => Promise<void> | void;
  undo: () => Promise<void> | void;
}

interface UndoRedoState {
  past: Command[]; // max 50 entries
  future: Command[];
  canUndo: boolean;
  canRedo: boolean;
  executeCommand: (cmd: Command) => Promise<void>;
  undo: () => Promise<void>;
  redo: () => Promise<void>;
  clear: () => void;
}

export const useUndoRedoStore = create<UndoRedoState>((set, get) => ({
  past: [],
  future: [],
  canUndo: false,
  canRedo: false,

  executeCommand: async (cmd) => {
    await cmd.execute();
    set((state) => {
      const newPast = [...state.past, cmd].slice(-50); // max 50
      return { past: newPast, future: [], canUndo: true, canRedo: false };
    });
  },

  undo: async () => {
    const { past } = get();
    if (past.length === 0) return;
    const last = past[past.length - 1];
    await last.undo();
    set((state) => ({
      past: state.past.slice(0, -1),
      future: [last, ...state.future],
      canUndo: state.past.length > 1,
      canRedo: true,
    }));
  },

  redo: async () => {
    const { future } = get();
    if (future.length === 0) return;
    const next = future[0];
    await next.execute();
    set((state) => ({
      past: [...state.past, next].slice(-50),
      future: state.future.slice(1),
      canUndo: true,
      canRedo: state.future.length > 1,
    }));
  },

  clear: () => set({ past: [], future: [], canUndo: false, canRedo: false }),
}));
