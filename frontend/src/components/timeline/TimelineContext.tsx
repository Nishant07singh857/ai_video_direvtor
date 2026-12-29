import React, { createContext, useContext, useEffect, useMemo, ReactNode } from 'react';
import { useTimelineStore } from '@/store/timelineStore';

/**
 * Single source of truth: the zustand timeline store. This context is
 * only a view over it (split so playhead moves don't re-render every
 * clip) — selection/playhead/zoom/duration written here are the same
 * values the editor page and inspector panels read. Previously the
 * context and the store were two unsynced copies, so clip clicks never
 * reached the panels and playhead time never reached the page.
 */
interface TimelineEditorState {
  duration: number;
  zoom: number;
  selectedClipId: string | null;
  setCurrentTime: (time: number) => void;
  setZoom: (zoom: number) => void;
  setDuration: (duration: number) => void;
  setSelectedClipId: (id: string | null) => void;
}

interface TimelineState extends TimelineEditorState {
  currentTime: number;
}

const TimelineEditorContext = createContext<TimelineEditorState | undefined>(undefined);
const PlayheadContext = createContext<number>(0);

export const TimelineProvider = ({ children, initialDuration = 60 }: { children: ReactNode, initialDuration?: number }) => {
  const currentTime = useTimelineStore((s) => s.currentTime);
  const duration = useTimelineStore((s) => s.duration);
  const zoom = useTimelineStore((s) => s.zoom);
  const selectedClipId = useTimelineStore((s) => s.selectedClipId);
  const setCurrentTime = useTimelineStore((s) => s.setCurrentTime);
  const setZoom = useTimelineStore((s) => s.setZoom);
  const setDuration = useTimelineStore((s) => s.setDuration);
  const setSelectedClipId = useTimelineStore((s) => s.setSelectedClipId);

  useEffect(() => {
    if (initialDuration > 0) setDuration(initialDuration);
  }, [initialDuration, setDuration]);

  const editorState = useMemo<TimelineEditorState>(
    () => ({ duration, zoom, selectedClipId, setCurrentTime, setZoom, setDuration, setSelectedClipId }),
    [duration, zoom, selectedClipId, setCurrentTime, setZoom, setDuration, setSelectedClipId]
  );

  return (
    <TimelineEditorContext.Provider value={editorState}>
      <PlayheadContext.Provider value={currentTime}>
        {children}
      </PlayheadContext.Provider>
    </TimelineEditorContext.Provider>
  );
};

export const useTimelineEditor = () => {
  const context = useContext(TimelineEditorContext);
  if (!context) {
    throw new Error('useTimelineEditor must be used within a TimelineProvider');
  }
  return context;
};

export const usePlayheadTime = () => useContext(PlayheadContext);

export const useTimeline = (): TimelineState => {
  const editor = useTimelineEditor();
  const currentTime = usePlayheadTime();
  return useMemo(() => ({ ...editor, currentTime }), [editor, currentTime]);
};
