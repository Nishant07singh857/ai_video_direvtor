import { create } from 'zustand';
import { TrackData } from '@/components/timeline/Track';
import { ClipData } from '@/components/timeline/Clip';
import { useUndoRedoStore } from './undoRedoStore';

export interface TimelineState {
  tracks: TrackData[];
  currentTime: number;
  duration: number;
  zoom: number;
  selectedClipId: string | null;
  timelineId: string | null;
  projectId: string | null;

  setTracks: (tracks: TrackData[]) => void;
  setCurrentTime: (time: number) => void;
  setDuration: (duration: number) => void;
  setZoom: (zoom: number) => void;
  setSelectedClipId: (id: string | null) => void;
  setTimelineId: (id: string | null) => void;
  setProjectId: (id: string | null) => void;

  addClip: (clip: ClipData, targetTrackId?: string) => Promise<void>;
  removeClip: (clipId: string) => Promise<void>;
  updateClip: (clipId: string, updates: Partial<ClipData>) => Promise<void>;
  moveClip: (clipId: string, targetTrackId: string, newStartTime: number) => Promise<void>;
}

export const useTimelineStore = create<TimelineState>((set, get) => ({
  tracks: [],
  currentTime: 0,
  duration: 60,
  zoom: 10,
  selectedClipId: null,
  timelineId: null,
  projectId: null,

  setTracks: (tracks) => set({ tracks }),
  setCurrentTime: (currentTime) => set({ currentTime }),
  setDuration: (duration) => set({ duration }),
  setZoom: (zoom) => set({ zoom }),
  setSelectedClipId: (selectedClipId) => set({ selectedClipId }),
  setTimelineId: (timelineId) => set({ timelineId }),
  setProjectId: (projectId) => set({ projectId }),

  addClip: async (clip: ClipData, targetTrackId?: string) => {
    const undoRedo = useUndoRedoStore.getState();
    const trackId = targetTrackId || clip.trackId || get().tracks[0]?.id;
    if (!trackId) {
      console.warn('Cannot add clip: No track available');
      return;
    }

    const commandId =
      typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID()
        : `cmd-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

    await undoRedo.executeCommand({
      id: commandId,
      description: `Add clip ${clip.name || clip.id}`,
      timestamp: Date.now(),
      execute: () => {
        set((state) => {
          const nextTracks = state.tracks.map((track) => {
            if (track.id === trackId) {
              return {
                ...track,
                clips: [...track.clips, { ...clip, trackId }].sort(
                  (a, b) => a.startTime - b.startTime
                ),
              };
            }
            return track;
          });
          return { tracks: nextTracks };
        });
      },
      undo: () => {
        set((state) => {
          const nextTracks = state.tracks.map((track) => ({
            ...track,
            clips: track.clips.filter((c) => c.id !== clip.id),
          }));
          return {
            tracks: nextTracks,
            selectedClipId:
              state.selectedClipId === clip.id ? null : state.selectedClipId,
          };
        });
      },
    });
  },

  removeClip: async (clipId: string) => {
    const { tracks } = get();
    let targetTrack: TrackData | undefined;
    let targetClip: ClipData | undefined;
    let clipIndex = -1;

    for (const track of tracks) {
      const idx = track.clips.findIndex((c) => c.id === clipId);
      if (idx !== -1) {
        targetTrack = track;
        targetClip = { ...track.clips[idx] };
        clipIndex = idx;
        break;
      }
    }

    if (!targetTrack || !targetClip) {
      console.warn(`Clip ${clipId} not found to remove`);
      return;
    }

    const trackId = targetTrack.id;
    const savedClip = targetClip;
    const savedIndex = clipIndex;
    const undoRedo = useUndoRedoStore.getState();
    const commandId =
      typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID()
        : `cmd-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

    await undoRedo.executeCommand({
      id: commandId,
      description: `Remove clip ${savedClip.name || clipId}`,
      timestamp: Date.now(),
      execute: () => {
        set((state) => ({
          tracks: state.tracks.map((t) =>
            t.id === trackId
              ? { ...t, clips: t.clips.filter((c) => c.id !== clipId) }
              : t
          ),
          selectedClipId:
            state.selectedClipId === clipId ? null : state.selectedClipId,
        }));
      },
      undo: () => {
        set((state) => ({
          tracks: state.tracks.map((t) => {
            if (t.id === trackId) {
              const newClips = [...t.clips];
              newClips.splice(savedIndex, 0, savedClip);
              return {
                ...t,
                clips: newClips.sort((a, b) => a.startTime - b.startTime),
              };
            }
            return t;
          }),
        }));
      },
    });
  },

  updateClip: async (clipId: string, updates: Partial<ClipData>) => {
    const { tracks } = get();
    let originalClip: ClipData | undefined;
    let trackId: string | undefined;

    for (const track of tracks) {
      const found = track.clips.find((c) => c.id === clipId);
      if (found) {
        originalClip = { ...found };
        trackId = track.id;
        break;
      }
    }

    if (!originalClip || !trackId) {
      console.warn(`Clip ${clipId} not found to update`);
      return;
    }

    const previousState = { ...originalClip };
    const undoRedo = useUndoRedoStore.getState();
    const commandId =
      typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID()
        : `cmd-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

    await undoRedo.executeCommand({
      id: commandId,
      description: `Update clip ${originalClip.name || clipId}`,
      timestamp: Date.now(),
      execute: () => {
        set((state) => ({
          tracks: state.tracks.map((t) => ({
            ...t,
            clips: t.clips
              .map((c) => (c.id === clipId ? { ...c, ...updates } : c))
              .sort((a, b) => a.startTime - b.startTime),
          })),
        }));
      },
      undo: () => {
        set((state) => ({
          tracks: state.tracks.map((t) => ({
            ...t,
            clips: t.clips
              .map((c) => (c.id === clipId ? { ...c, ...previousState } : c))
              .sort((a, b) => a.startTime - b.startTime),
          })),
        }));
      },
    });
  },

  moveClip: async (
    clipId: string,
    targetTrackId: string,
    newStartTime: number
  ) => {
    const { tracks } = get();
    let originalClip: ClipData | undefined;
    let sourceTrackId: string | undefined;

    for (const track of tracks) {
      const found = track.clips.find((c) => c.id === clipId);
      if (found) {
        originalClip = { ...found };
        sourceTrackId = track.id;
        break;
      }
    }

    if (!originalClip || !sourceTrackId) return;

    const previousTrackId = sourceTrackId;
    const previousStartTime = originalClip.startTime;
    const undoRedo = useUndoRedoStore.getState();
    const commandId =
      typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID()
        : `cmd-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

    await undoRedo.executeCommand({
      id: commandId,
      description: `Move clip ${originalClip.name || clipId}`,
      timestamp: Date.now(),
      execute: () => {
        set((state) => {
          const clipCopy = {
            ...originalClip!,
            startTime: newStartTime,
            trackId: targetTrackId,
          };
          return {
            tracks: state.tracks.map((t) => {
              if (t.id === previousTrackId && previousTrackId === targetTrackId) {
                return {
                  ...t,
                  clips: t.clips
                    .map((c) => (c.id === clipId ? clipCopy : c))
                    .sort((a, b) => a.startTime - b.startTime),
                };
              }
              if (t.id === previousTrackId) {
                return {
                  ...t,
                  clips: t.clips.filter((c) => c.id !== clipId),
                };
              }
              if (t.id === targetTrackId) {
                return {
                  ...t,
                  clips: [...t.clips, clipCopy].sort(
                    (a, b) => a.startTime - b.startTime
                  ),
                };
              }
              return t;
            }),
          };
        });
      },
      undo: () => {
        set((state) => {
          const revertedClip = {
            ...originalClip!,
            startTime: previousStartTime,
            trackId: previousTrackId,
          };
          return {
            tracks: state.tracks.map((t) => {
              if (t.id === previousTrackId && previousTrackId === targetTrackId) {
                return {
                  ...t,
                  clips: t.clips
                    .map((c) => (c.id === clipId ? revertedClip : c))
                    .sort((a, b) => a.startTime - b.startTime),
                };
              }
              if (t.id === targetTrackId) {
                return {
                  ...t,
                  clips: t.clips.filter((c) => c.id !== clipId),
                };
              }
              if (t.id === previousTrackId) {
                return {
                  ...t,
                  clips: [...t.clips, revertedClip].sort(
                    (a, b) => a.startTime - b.startTime
                  ),
                };
              }
              return t;
            }),
          };
        });
      },
    });
  },
}));
