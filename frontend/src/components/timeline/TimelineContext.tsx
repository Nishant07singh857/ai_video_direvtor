import React, { createContext, useContext, useMemo, useState, ReactNode } from 'react';

/**
 * Split into two contexts on purpose: `currentTime` changes on every
 * playhead move, so keeping it in the same context as zoom/selection made
 * every Clip/Track/Ruler consumer re-render while scrubbing or playing.
 * Clips and tracks subscribe only to the stable editor state; only the
 * Playhead (and TimelineInner, which splits at the playhead) subscribe
 * to the time.
 */
interface TimelineEditorState {
  duration: number; // in seconds
  zoom: number; // pixels per second
  selectedClipId: string | null;
  setCurrentTime: (time: number) => void;
  setZoom: (zoom: number) => void;
  setDuration: (duration: number) => void;
  setSelectedClipId: (id: string | null) => void;
}

interface TimelineState extends TimelineEditorState {
  currentTime: number; // in seconds
}

const TimelineEditorContext = createContext<TimelineEditorState | undefined>(undefined);
const PlayheadContext = createContext<number>(0);

export const TimelineProvider = ({ children, initialDuration = 60 }: { children: ReactNode, initialDuration?: number }) => {
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(initialDuration);
  const [zoom, setZoom] = useState(10); // 10 pixels per second as default
  const [selectedClipId, setSelectedClipId] = useState<string | null>(null);

  const editorState = useMemo<TimelineEditorState>(
    () => ({ duration, zoom, selectedClipId, setCurrentTime, setZoom, setDuration, setSelectedClipId }),
    [duration, zoom, selectedClipId]
  );

  return (
    <TimelineEditorContext.Provider value={editorState}>
      <PlayheadContext.Provider value={currentTime}>
        {children}
      </PlayheadContext.Provider>
    </TimelineEditorContext.Provider>
  );
};

/** Stable editor state only — does not re-render on playhead moves. */
export const useTimelineEditor = () => {
  const context = useContext(TimelineEditorContext);
  if (!context) {
    throw new Error('useTimelineEditor must be used within a TimelineProvider');
  }
  return context;
};

/** Playhead time in seconds — re-renders on every playhead move. */
export const usePlayheadTime = () => useContext(PlayheadContext);

/** Full state including currentTime; subscribes to playhead moves. */
export const useTimeline = (): TimelineState => {
  const editor = useTimelineEditor();
  const currentTime = usePlayheadTime();
  return useMemo(() => ({ ...editor, currentTime }), [editor, currentTime]);
};
