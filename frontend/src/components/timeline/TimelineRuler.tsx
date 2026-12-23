import React, { useMemo, useRef } from 'react';
import { usePlayheadTime, useTimelineEditor } from './TimelineContext';

export const TimelineRuler = () => {
  const { duration, zoom, setCurrentTime } = useTimelineEditor();
  const currentTime = usePlayheadTime();
  const rulerRef = useRef<HTMLDivElement>(null);

  const handleRulerClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!rulerRef.current) return;
    const rect = rulerRef.current.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const time = Math.max(0, Math.min(x / zoom, duration));
    setCurrentTime(time);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    const step = e.shiftKey ? 5 : 1;
    let next: number | null = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowUp') next = currentTime + step;
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') next = currentTime - step;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = duration;
    if (next !== null) {
      e.preventDefault();
      e.stopPropagation();
      setCurrentTime(Math.max(0, Math.min(duration, next)));
    }
  };

  // Generate ticks based on zoom level and duration
  const ticks = useMemo(() => {
    const result: number[] = [];
    const tickInterval = zoom > 50 ? 1 : zoom > 10 ? 5 : 10; // seconds per tick
    for (let i = 0; i <= duration; i += tickInterval) {
      result.push(i);
    }
    return result;
  }, [duration, zoom]);

  function formatTime(seconds: number): string {
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s.toString().padStart(2, '0')}`;
  }

  return (
    <div
      ref={rulerRef}
      role="slider"
      tabIndex={0}
      aria-label="Playhead position"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(currentTime)}
      aria-valuetext={`${formatTime(currentTime)} of ${formatTime(duration)}`}
      className="relative h-8 bg-nle-panelLight border-b border-nle-border cursor-pointer overflow-hidden group focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-400"
      style={{ width: `${duration * zoom}px`, minWidth: '100%' }}
      onClick={handleRulerClick}
      onKeyDown={handleKeyDown}
    >
      {ticks.map((tick) => (
        <div
          key={tick}
          aria-hidden="true"
          className="absolute top-0 bottom-0 border-l border-nle-border flex flex-col justify-end text-[10px] text-nle-textMuted pl-1 pb-0.5 select-none"
          style={{ left: `${tick * zoom}px` }}
        >
          {formatTime(tick)}
        </div>
      ))}
    </div>
  );
};
