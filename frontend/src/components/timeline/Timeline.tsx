import React, { useState, useEffect, useCallback } from 'react';
import { DndContext, DragEndEvent, DragOverlay, useSensor, useSensors, PointerSensor } from '@dnd-kit/core';
import { restrictToWindowEdges } from '@dnd-kit/modifiers';
import { TimelineProvider, useTimeline } from './TimelineContext';
import { TimelineRuler } from './TimelineRuler';
import { Playhead } from './Playhead';
import { Track, TrackData } from './Track';
import { Clip, ClipData } from './Clip';
import { Scissors, Trash2 } from 'lucide-react';
import { TransitionPicker } from './TransitionPicker';
import { useKeyboardShortcuts } from '@/hooks/useKeyboardShortcuts';
import { useUndoRedoStore } from '@/store/undoRedoStore';
import { useTimelineStore } from '@/store/timelineStore';

interface TimelineProps {
  initialTracks: TrackData[];
  duration?: number;
  onChange?: (tracks: TrackData[]) => void | Promise<void>;
  onPlaybackRateChange?: (rate: number) => void;
  onPlayheadSeek?: (time: number) => void;
  disabled?: boolean;
}

const TimelineInner: React.FC<{
  tracks: TrackData[];
  setTracks: React.Dispatch<React.SetStateAction<TrackData[]>>;
  onChange?: (tracks: TrackData[]) => void | Promise<void>;
  onPlaybackRateChange?: (rate: number) => void;
  onPlayheadSeek?: (time: number) => void;
  disabled?: boolean;
}> = ({ tracks, setTracks, onChange, onPlaybackRateChange, onPlayheadSeek, disabled = false }) => {
  const { zoom, setZoom, duration, currentTime, setCurrentTime, selectedClipId, setSelectedClipId } = useTimeline();
  const [activeClip, setActiveClip] = useState<ClipData | null>(null);
  const [transitionTarget, setTransitionTarget] = useState<{ clipId: string; nextClipId: string } | null>(null);
  const [transitions, setTransitions] = useState<Record<string, { type: string; duration: number }>>({});
  const [shuttleRate, setShuttleRate] = useState<number>(0);

  // Global undo/redo keyboard listener
  useKeyboardShortcuts();

  // Playhead moves (ruler click, keyboard) seek the monitor too; the
  // page guards against feedback from video timeupdate.
  const seekRef = React.useRef(onPlayheadSeek);
  seekRef.current = onPlayheadSeek;
  const firstSeek = React.useRef(true);
  useEffect(() => {
    if (firstSeek.current) { firstSeek.current = false; return; }
    seekRef.current?.(currentTime);
  }, [currentTime]);

  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: {
        distance: 5, // require 5px movement before drag starts to allow clicking
      },
    })
  );

  // Ripple delete: when a clip is deleted, shift subsequent clips left by deleted clip's duration
  const rippleDeleteClip = useCallback(
    (clipIdToDelete: string) => {
      const prevTracks = tracks;
      let deleted = false;
      const newTracks = tracks.map((track) => {
        const clipIndex = track.clips.findIndex((c) => c.id === clipIdToDelete);
        if (clipIndex === -1) return track;

        deleted = true;
        const targetClip = track.clips[clipIndex];
        const deletedDuration = targetClip.duration;
        const deletedStart = targetClip.startTime;

        // Filter out deleted clip
        const remainingClips = track.clips.filter((c) => c.id !== clipIdToDelete);

        // Shift subsequent clips left by deleted clip's duration
        const shiftedClips = remainingClips.map((c) => {
          if (c.startTime > deletedStart) {
            return {
              ...c,
              startTime: Math.max(0, c.startTime - deletedDuration),
            };
          }
          return c;
        });

        return {
          ...track,
          clips: shiftedClips,
        };
      });

      if (deleted) {
        const commandId =
          typeof crypto !== 'undefined' && crypto.randomUUID
            ? crypto.randomUUID()
            : `del-${Date.now()}`;
        void useUndoRedoStore.getState().executeCommand({
          id: commandId,
          description: `Delete clip ${clipIdToDelete}`,
          timestamp: Date.now(),
          execute: () => {
            setTracks(newTracks);
            setSelectedClipId(null);
            void Promise.resolve(onChange?.(newTracks)).catch(() => {
              setTracks(prevTracks);
            });
          },
          undo: () => {
            setTracks(prevTracks);
            void Promise.resolve(onChange?.(prevTracks)).catch(console.error);
          },
        });
      }
    },
    [tracks, setTracks, onChange, setSelectedClipId]
  );

  // Clip split: at playhead position, split clip into two with shortcut 'S' key
  const splitClipAtPlayhead = useCallback(() => {
    const playheadTime = currentTime;
    const prevTracks = tracks;
    let splitOccurred = false;

    const newTracks = tracks.map((track) => {
      // Find candidate clip: if selected clip is on this track and intersects playhead, prioritize it;
      // otherwise, find any clip on this track intersecting playhead
      const candidateClip = track.clips.find((c) => {
        if (selectedClipId) {
          return (
            c.id === selectedClipId &&
            playheadTime > c.startTime &&
            playheadTime < c.startTime + c.duration
          );
        }
        return playheadTime > c.startTime && playheadTime < c.startTime + c.duration;
      });

      if (!candidateClip) return track;

      splitOccurred = true;
      const splitOffset = playheadTime - candidateClip.startTime;
      const firstDuration = splitOffset;
      const secondDuration = candidateClip.duration - splitOffset;

      const clip1: ClipData = {
        ...candidateClip,
        id: `${candidateClip.id}-split1`,
        duration: firstDuration,
      };

      const clip2: ClipData = {
        ...candidateClip,
        id: `${candidateClip.id}-split2-${Date.now().toString(36)}`,
        startTime: playheadTime,
        duration: secondDuration,
      };

      const otherClips = track.clips.filter((c) => c.id !== candidateClip.id);
      return {
        ...track,
        clips: [...otherClips, clip1, clip2].sort((a, b) => a.startTime - b.startTime),
      };
    });

    if (splitOccurred) {
      const commandId =
        typeof crypto !== 'undefined' && crypto.randomUUID
          ? crypto.randomUUID()
          : `split-${Date.now()}`;
      void useUndoRedoStore.getState().executeCommand({
        id: commandId,
        description: `Split clip at ${currentTime.toFixed(2)}s`,
        timestamp: Date.now(),
        execute: () => {
          setTracks(newTracks);
          void Promise.resolve(onChange?.(newTracks)).catch(() => {
            setTracks(prevTracks);
          });
        },
        undo: () => {
          setTracks(prevTracks);
          void Promise.resolve(onChange?.(prevTracks)).catch(console.error);
        },
      });
    }
  }, [tracks, currentTime, selectedClipId, setTracks, onChange]);

  const rippleTrimSelected = useCallback(
    (delta: number) => {
      if (!selectedClipId) return;
      const prevTracks = tracks;
      let changed = false;
      const newTracks = tracks.map((track) => {
        const sorted = [...track.clips].sort((a, b) => a.startTime - b.startTime);
        const idx = sorted.findIndex((c) => c.id === selectedClipId);
        if (idx === -1) return track;
        const target = sorted[idx];
        const nextDur = Math.max(0.2, target.duration + delta);
        const applied = nextDur - target.duration;
        if (Math.abs(applied) < 1e-4) return track;
        changed = true;
        sorted[idx] = { ...target, duration: nextDur };
        for (let i = idx + 1; i < sorted.length; i++) {
          sorted[i] = { ...sorted[i], startTime: Math.max(0, sorted[i].startTime + applied) };
        }
        return { ...track, clips: sorted };
      });
      if (changed) {
        const commandId = typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : `trim-${Date.now()}`;
        void useUndoRedoStore.getState().executeCommand({
          id: commandId,
          description: `Ripple trim clip (${delta > 0 ? '+' : ''}${delta}s)`,
          timestamp: Date.now(),
          execute: () => {
            setTracks(newTracks);
            void Promise.resolve(onChange?.(newTracks)).catch(() => setTracks(prevTracks));
          },
          undo: () => {
            setTracks(prevTracks);
            void Promise.resolve(onChange?.(prevTracks)).catch(console.error);
          },
        });
      }
    },
    [selectedClipId, tracks, setTracks, onChange]
  );

  // Keyboard shortcut listener for Delete, 'S' split, J/K/L shuttle, and frame steps
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (disabled) return;
      const target = e.target as HTMLElement;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }

      if (e.key === 'Delete' || e.key === 'Backspace') {
        if (selectedClipId) {
          e.preventDefault();
          rippleDeleteClip(selectedClipId);
        }
      } else if (e.key === 's' || e.key === 'S') {
        e.preventDefault();
        splitClipAtPlayhead();
      } else if (e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        setShuttleRate(0);
        onPlaybackRateChange?.(0);
      } else if (e.key === 'l' || e.key === 'L') {
        e.preventDefault();
        setShuttleRate((r) => {
          const next = r < 1 ? 1 : Math.min(4, r * 2);
          onPlaybackRateChange?.(next);
          return next;
        });
      } else if (e.key === 'j' || e.key === 'J') {
        e.preventDefault();
        setShuttleRate((r) => {
          const next = r > -1 ? -1 : Math.max(-4, r * 2);
          onPlaybackRateChange?.(next);
          return next;
        });
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        const step = (e.shiftKey ? 0.5 : 1 / 30) * (e.key === 'ArrowLeft' ? -1 : 1);
        const nextTime = Math.max(0, Math.min(duration, currentTime + step));
        setCurrentTime(nextTime);
        onPlayheadSeek?.(nextTime);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [disabled, selectedClipId, rippleDeleteClip, splitClipAtPlayhead, duration, currentTime, setCurrentTime, onPlaybackRateChange, onPlayheadSeek]);

  const handleDragStart = (event: any) => {
    const { active } = event;
    const clip = active.data.current?.clip as ClipData;
    if (clip) {
      setActiveClip(clip);
    }
  };

  const handleDragEnd = (event: DragEndEvent) => {
    setActiveClip(null);
    if (disabled) return;
    const { active, over, delta } = event;

    if (!over || !active.data.current) return;

    const clip = active.data.current.clip as ClipData;
    const sourceTrackId = clip.trackId;
    const targetTrackId = (over.data.current?.trackId || over.id) as string;

    // Calculate new start time based on horizontal pixel movement
    // delta.x is the movement in pixels.
    // newTime = oldTime + (delta.x / zoom)
    let newStartTime = clip.startTime + delta.x / zoom;

    // Constrain to timeline boundaries (0 to duration - clip.duration)
    newStartTime = Math.max(0, Math.min(newStartTime, duration - clip.duration));

    const currentTracks = tracks;
    const sourceTrack = currentTracks.find((track) => track.id === sourceTrackId);
    const targetTrack = currentTracks.find((track) => track.id === targetTrackId);
    if (!sourceTrack || !targetTrack || sourceTrack.type !== targetTrack.type) return;
    const newTracks = currentTracks.map((track) => ({ ...track, clips: [...track.clips] }));

    // Create a deep copy to mutate safely
    // Find source track and remove clip
    const srcTrackIndex = newTracks.findIndex((t) => t.id === sourceTrackId);
    if (srcTrackIndex === -1) return;

    const clipIndex = newTracks[srcTrackIndex].clips.findIndex((c) => c.id === clip.id);
    if (clipIndex === -1) return;

    const [movedClip] = newTracks[srcTrackIndex].clips.splice(clipIndex, 1);

    // Update clip time
    movedClip.startTime = newStartTime;
    movedClip.trackId = targetTrackId;

    // Find target track and add clip
    const targetTrackIndex = newTracks.findIndex((t) => t.id === targetTrackId);
    if (targetTrackIndex !== -1) {
      newTracks[targetTrackIndex].clips.push(movedClip);
    }

    const prevTracks = currentTracks;
    const commandId =
      typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID()
        : `move-${Date.now()}`;

    void useUndoRedoStore.getState().executeCommand({
      id: commandId,
      description: `Move clip ${movedClip.name}`,
      timestamp: Date.now(),
      execute: () => {
        setTracks(newTracks);
        void Promise.resolve(onChange?.(newTracks)).catch(() => {
          setTracks(prevTracks);
        });
      },
      undo: () => {
        setTracks(prevTracks);
        void Promise.resolve(onChange?.(prevTracks)).catch(console.error);
      },
    });
  };

  const openTransitionPicker = useCallback((clipId: string, nextClipId: string) => {
    setTransitionTarget({ clipId, nextClipId });
  }, []);

  const handleTransitionApplied = useCallback(
    (transition: { type: string; duration: number }) => {
      if (!transitionTarget) return;
      const { clipId, nextClipId } = transitionTarget;
      const key = `${clipId}_${nextClipId}`;
      setTransitions((prev) => ({
        ...prev,
        [key]: transition,
      }));

      const newTracks = tracks.map((track) => ({
        ...track,
        clips: track.clips.map((c) => {
          if (c.id === clipId) {
            return {
              ...c,
              transition: {
                type: transition.type,
                duration: transition.duration,
                nextClipId,
              },
            };
          }
          return c;
        }),
      }));

      setTracks(newTracks);
      void Promise.resolve(onChange?.(newTracks)).catch(console.error);
      setTransitionTarget(null);
    },
    [transitionTarget, tracks, setTracks, onChange]
  );

  return (
    <DndContext
      sensors={sensors}
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
      modifiers={[restrictToWindowEdges]}
    >
      <div className="flex flex-col w-full h-full bg-nle-bg text-nle-text overflow-hidden border-t border-nle-border font-nle">
        {/* Toolbar / Header */}
        <div className="flex justify-between items-center p-2 bg-nle-panelLight border-b border-nle-border z-20">
          <div className="flex items-center space-x-3">
            <h2 className="text-nle-xs font-semibold text-nle-textMuted uppercase tracking-wider">
              Timeline
            </h2>
            <div className="flex items-center space-x-1 border-l border-nle-border pl-3">
              <button
                className="px-2 py-0.5 hover:bg-nle-panel rounded text-nle-xs transition-colors flex items-center space-x-1 text-nle-textMuted hover:text-white disabled:opacity-40"
                disabled={disabled}
                onClick={splitClipAtPlayhead}
                title="Split clip at playhead (S key)"
              >
                <Scissors size={12} />
                <span>Split (S)</span>
              </button>
              <button
                className="px-2 py-0.5 hover:bg-nle-panel rounded text-nle-xs transition-colors flex items-center space-x-1 text-nle-textMuted hover:text-red-400 disabled:opacity-40"
                disabled={disabled || !selectedClipId}
                onClick={() => selectedClipId && rippleDeleteClip(selectedClipId)}
                title="Ripple Delete selected clip (Delete key)"
              >
                <Trash2 size={12} />
                <span>Ripple Del</span>
              </button>
              <button
                className="px-2 py-0.5 hover:bg-nle-panel rounded text-nle-xs transition-colors text-nle-textMuted hover:text-white disabled:opacity-40"
                disabled={disabled || !selectedClipId}
                onClick={() => rippleTrimSelected(-0.25)}
                title="Ripple Trim -0.25s"
              >
                Trim -0.25s
              </button>
              <button
                className="px-2 py-0.5 hover:bg-nle-panel rounded text-nle-xs transition-colors text-nle-textMuted hover:text-white disabled:opacity-40"
                disabled={disabled || !selectedClipId}
                onClick={() => rippleTrimSelected(0.25)}
                title="Ripple Trim +0.25s"
              >
                Trim +0.25s
              </button>
              <span className="text-[10px] text-nle-textMuted font-mono pl-2">
                J/K/L: {shuttleRate === 0 ? 'Paused' : `${shuttleRate}x`}
              </span>
            </div>
          </div>

          <div className="flex items-center space-x-2 bg-nle-bg rounded p-1 border border-nle-border">
            <button
              className="px-2 py-0.5 hover:bg-nle-panelLight rounded text-nle-xs transition-colors"
              disabled={disabled}
              onClick={() => setZoom(Math.max(1, zoom - 5))}
            >
              -
            </button>
            <span className="text-[10px] text-nle-textMuted font-mono w-16 text-center">
              {zoom} px/s
            </span>
            <button
              className="px-2 py-0.5 hover:bg-nle-panelLight rounded text-nle-xs transition-colors"
              disabled={disabled}
              onClick={() => setZoom(Math.min(100, zoom + 5))}
            >
              +
            </button>
          </div>
        </div>

        <div className="flex-grow flex flex-col overflow-auto relative">
          <div className="flex w-full sticky top-0 z-40 bg-nle-panel">
            {/* Header placeholder matching track header width */}
            <div className="w-48 flex-shrink-0 bg-nle-panelLight border-r border-nle-border border-b border-nle-border" />
            {/* Ruler */}
            <div className="flex-grow relative overflow-hidden bg-nle-panelLight border-b border-nle-border">
              <TimelineRuler />
            </div>
          </div>

          {/* Tracks Area */}
          <div className="relative flex-grow w-full overflow-y-auto overflow-x-auto bg-nle-trackAltBg">
            {/* Playhead overlay covering all tracks */}
            <div className="absolute top-0 bottom-0 left-48 right-0 pointer-events-none overflow-hidden z-20">
              <div className="relative w-full h-full">
                <Playhead />
              </div>
            </div>

            <div className="flex flex-col w-full min-w-max">
              {tracks.map((track) => (
                <Track
                  key={track.id}
                  track={track}
                  onOpenTransitionPicker={openTransitionPicker}
                  transitions={transitions}
                />
              ))}
            </div>
          </div>
        </div>
      </div>

      <DragOverlay dropAnimation={null}>
        {activeClip ? (
          <div
            className={`absolute top-0 rounded-sm border border-black/50 shadow-sm overflow-hidden flex items-center px-2 text-nle-xs text-white opacity-80 ${
              activeClip.color || 'bg-nle-accent'
            }`}
            style={{
              width: `${activeClip.duration * zoom}px`,
              height: '76px', // match the track inner height
              marginTop: '2px',
            }}
          >
            <span className="truncate w-full font-medium">{activeClip.name}</span>
          </div>
        ) : null}
      </DragOverlay>

      {/* Transition Picker Popover Modal */}
      {transitionTarget && (
        <TransitionPicker
          clipId={transitionTarget.clipId}
          nextClipId={transitionTarget.nextClipId}
          isOpen={true}
          onClose={() => setTransitionTarget(null)}
          onApplied={handleTransitionApplied}
          currentTransition={
            transitions[`${transitionTarget.clipId}_${transitionTarget.nextClipId}`]
          }
        />
      )}
    </DndContext>
  );
};

export const Timeline: React.FC<TimelineProps> = ({
  initialTracks,
  duration = 60,
  onChange,
  onPlaybackRateChange,
  onPlayheadSeek,
  disabled = false,
}) => {
  const [tracks, setTracks] = useState<TrackData[]>(initialTracks);
  const signature = (list: TrackData[]) => list.map(t =>
    `${t.id}:${t.clips.map(c => `${c.id}@${c.startTime}+${c.duration}`).join(',')}`).join('|');
  const localSignature = React.useRef(signature(initialTracks));

  // Parent re-renders (media refresh, version bump after save) must not
  // clobber local edits with identical content; only adopt genuinely
  // different tracks.
  useEffect(() => {
    if (signature(initialTracks) !== localSignature.current) {
      localSignature.current = signature(initialTracks);
      setTracks(initialTracks);
    }
  }, [initialTracks]);

  const setTracksSynced: React.Dispatch<React.SetStateAction<TrackData[]>> =
    useCallback((action) => {
      setTracks((prev) => {
        const next = typeof action === 'function'
          ? (action as (p: TrackData[]) => TrackData[])(prev) : action;
        localSignature.current = signature(next);
        // Keep the shared store in sync so panels (Smart Cut etc.)
        // see the real tracks instead of an empty copy.
        useTimelineStore.getState().setTracks(next);
        return next;
      });
    }, []);

  useEffect(() => {
    useTimelineStore.getState().setTracks(tracks);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <TimelineProvider initialDuration={duration}>
      <TimelineInner
        tracks={tracks}
        setTracks={setTracksSynced}
        onChange={onChange}
        onPlaybackRateChange={onPlaybackRateChange}
        onPlayheadSeek={onPlayheadSeek}
        disabled={disabled}
      />
    </TimelineProvider>
  );
};
