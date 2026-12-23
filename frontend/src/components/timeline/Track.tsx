import React, { useEffect, useRef, useState } from 'react';
import { useDroppable } from '@dnd-kit/core';
import { Clip, ClipData } from './Clip';
import { useTimelineEditor } from './TimelineContext';
import { mediaApi } from '@/lib/api';

export interface TrackData {
  id: string;
  name: string;
  type: 'video' | 'audio' | 'text';
  trackIndex?: number;
  clips: ClipData[];
}

interface TrackProps {
  track: TrackData;
  onOpenTransitionPicker?: (clipId: string, nextClipId: string) => void;
  transitions?: Record<string, { type: string; duration: number }>;
}

// Memoized: waveform redraw is canvas work keyed on media/duration/zoom.
export const AudioWaveformCanvas: React.FC<{
  mediaId?: string;
  duration: number;
  zoom: number;
  height?: number;
}> = React.memo(function AudioWaveformCanvas({ mediaId, duration, zoom, height = 76 }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [waveformData, setWaveformData] = useState<number[] | null>(null);

  useEffect(() => {
    let isCancelled = false;
    if (!mediaId) return;

    mediaApi
      .getWaveform(mediaId)
      .then((res) => {
        if (!isCancelled && res.data) {
          const raw = res.data.waveform || res.data.data || [];
          setWaveformData(raw);
        }
      })
      .catch((err) => {
        console.warn('Waveform fetch error:', err);
      });

    return () => {
      isCancelled = true;
    };
  }, [mediaId]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const width = Math.max(1, Math.round(duration * zoom));
    canvas.width = width;
    canvas.height = height;

    ctx.clearRect(0, 0, width, height);

    const centerY = height / 2;
    const barWidth = 2;
    const gap = 1;
    const step = barWidth + gap;
    const totalBars = Math.floor(width / step);

    if (totalBars <= 0) return;

    const data = waveformData;
    ctx.fillStyle = '#a78bfa'; // violet-400 waveform color

    for (let i = 0; i < totalBars; i++) {
      let amp = 0.1;
      if (data && data.length > 0) {
        const startIdx = Math.floor((i / totalBars) * data.length);
        const endIdx = Math.min(data.length, Math.floor(((i + 1) / totalBars) * data.length));
        let maxVal = 0;
        for (let j = startIdx; j < endIdx; j++) {
          if (data[j] > maxVal) maxVal = data[j];
        }
        amp = maxVal || (data[startIdx] ?? 0.1);
      } else {
        // Unloaded/empty waveform displays a flat baseline rather than fabricated wave peaks
        amp = 0.0;
      }

      const barHeight = amp > 0 ? Math.max(2, amp * (height * 0.42)) : 1;
      const x = i * step;
      ctx.fillRect(x, centerY - barHeight, barWidth, barHeight * 2);
    }
  }, [waveformData, duration, zoom, height]);

  return (
    <canvas
      aria-hidden="true"
      ref={canvasRef}
      className="absolute inset-0 pointer-events-none opacity-80"
      style={{ width: `${duration * zoom}px`, height: `${height}px` }}
    />
  );
});

export const Track: React.FC<TrackProps> = ({ track, onOpenTransitionPicker, transitions }) => {
  const { duration, zoom } = useTimelineEditor();
  const { setNodeRef, isOver } = useDroppable({
    id: track.id,
    data: { type: 'track', trackId: track.id },
  });

  const isAudioTrack = track.type === 'audio';

  return (
    <div className="flex w-full border-b border-nle-border h-[80px] group bg-nle-trackBg even:bg-nle-trackAltBg relative">
      {/* Track Header */}
      <div className="w-48 flex-shrink-0 bg-nle-panel border-r border-nle-border px-3 py-2 flex flex-col justify-center sticky left-0 z-30 shadow-[2px_0_4px_rgba(0,0,0,0.1)]">
        <h3 className="text-nle-sm font-semibold text-nle-text truncate">{track.name}</h3>
        <span className="text-[10px] uppercase font-bold text-nle-textMuted tracking-wider mt-0.5">
          {track.type}
        </span>
      </div>

      {/* Track Content Area */}
      <div
        ref={setNodeRef}
        className={`relative flex-grow overflow-hidden transition-colors ${
          isOver ? 'bg-white/5' : 'bg-transparent group-hover:bg-white/[0.02]'
        }`}
      >
        {/* Subtle center baseline for audio tracks */}
        {isAudioTrack && (
          <div className="absolute left-0 right-0 top-1/2 -translate-y-1/2 border-b border-violet-500/20 pointer-events-none z-0" />
        )}

        <div
          className="relative h-full py-[2px]"
          style={{ width: `${duration * zoom}px`, minWidth: '100%' }}
        >
          {track.clips.map((clip) => (
            <Clip key={clip.id} clip={clip} isAudio={isAudioTrack} trackId={track.id} />
          ))}

          {/* Render transition drop-zones between adjacent clips */}
          {!isAudioTrack && (() => {
            const sortedClips = [...track.clips].sort((a, b) => a.startTime - b.startTime);
            return sortedClips.map((clip, index) => {
              if (index === sortedClips.length - 1) return null;
              const nextClip = sortedClips[index + 1];
              const transitionKey = `${clip.id}_${nextClip.id}`;
              const applied =
                transitions?.[transitionKey] ||
                (clip.transition?.nextClipId === nextClip.id ? clip.transition : undefined);
              const dropZoneLeft = nextClip.startTime * zoom - 8;

              return (
                <button
                  type="button"
                  key={`dropzone-${clip.id}-${nextClip.id}`}
                  className="absolute top-0 bottom-0 w-4 h-full cursor-pointer flex items-center justify-center group z-30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
                  style={{ left: `${Math.max(0, dropZoneLeft)}px` }}
                  onClick={(e) => {
                    e.stopPropagation();
                    onOpenTransitionPicker?.(clip.id, nextClip.id);
                  }}
                  aria-label={
                    applied
                      ? `Edit transition: ${applied.type} (${applied.duration || 1}s)`
                      : 'Add transition between clips'
                  }
                  title={
                    applied
                      ? `Transition: ${applied.type} (${applied.duration || 1}s)`
                      : 'Add transition'
                  }
                >
                  {applied ? (
                    <div className="px-1.5 py-0.5 rounded bg-blue-600/90 hover:bg-blue-500 border border-blue-400 text-[10px] font-bold text-white shadow-md flex items-center gap-0.5 truncate max-w-[56px] transition-transform hover:scale-105">
                      <span className="truncate">{applied.type.replace('_', ' ')}</span>
                    </div>
                  ) : (
                    <div className="w-full h-full bg-transparent hover:bg-blue-500/20 flex items-center justify-center transition-colors">
                      <span className="text-xs text-blue-400 opacity-0 group-hover:opacity-100 font-bold leading-none bg-blue-950/80 rounded px-0.5">
                        +
                      </span>
                    </div>
                  )}
                </button>
              );
            });
          })()}
        </div>
      </div>
    </div>
  );
};
