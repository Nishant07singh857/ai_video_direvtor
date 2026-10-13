'use client';
import React, { useState, useEffect, useCallback } from 'react';
import { multicamApi } from '@/lib/api';

interface Angle {
  id: string;
  label?: string;
  name?: string;
  camera_name?: string;
  sync_offset?: number;
  thumbnail_url?: string;
}

interface MulticamSequence {
  id: string;
  name: string;
  angles: Angle[];
  cuts?: { angle_id: string; at_time: number }[];
}

interface AngleViewerProps {
  projectId: string;
  timelineId?: string;
  currentTime?: number;
  gridType?: '2x2' | '3x3';
  onFlatten?: () => void;
}

export const AngleViewer: React.FC<AngleViewerProps> = ({
  projectId,
  timelineId,
  currentTime = 0,
  gridType = '2x2',
  onFlatten,
}) => {
  const [sequences, setSequences] = useState<MulticamSequence[]>([]);
  const [activeSeq, setActiveSeq] = useState<MulticamSequence | null>(null);
  const [activeAngleId, setActiveAngleId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [flattening, setFlattening] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const gridClass = gridType === '2x2' ? 'grid-cols-2' : 'grid-cols-3';

  const fetchSequences = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    try {
      const res = await multicamApi.listSequences(projectId);
      const seqs = res.data as MulticamSequence[];
      setSequences(seqs);
      if (seqs.length > 0) setActiveSeq(seqs[0]);
    } catch {
      setError('Could not load multicam sequences');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { fetchSequences(); }, [fetchSequences]);

  // When sequence changes, derive active angle from cuts at currentTime
  useEffect(() => {
    if (!activeSeq?.cuts?.length) return;
    const sorted = [...activeSeq.cuts].sort((a, b) => a.at_time - b.at_time);
    const activeCut = sorted.filter(c => c.at_time <= currentTime).pop();
    if (activeCut) setActiveAngleId(activeCut.angle_id);
  }, [activeSeq, currentTime]);

  const handleAngleSelect = async (angleId: string) => {
    if (!activeSeq) return;
    setActiveAngleId(angleId);
    try {
      const res = await multicamApi.cutToAngle(activeSeq.id, angleId, currentTime);
      // Refresh sequence to get updated cuts
      const updated = res.data as MulticamSequence;
      setActiveSeq(updated);
    } catch {
      setError('Failed to record cut');
    }
  };

  const handleFlatten = async () => {
    if (!activeSeq) return;
    setFlattening(true);
    try {
      await multicamApi.flattenSequence(activeSeq.id, timelineId);
      onFlatten?.();
    } catch {
      setError('Failed to flatten sequence');
    } finally {
      setFlattening(false);
    }
  };

  const angles = activeSeq?.angles ?? [];

  return (
    <div className="flex flex-col h-full w-full bg-neutral-900 text-neutral-100">
      {/* Header */}
      <div className="flex items-center justify-between px-3 py-2 border-b border-neutral-800">
        <div className="flex items-center gap-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
            Multicam
          </h2>
          {sequences.length > 1 && (
            <select
              value={activeSeq?.id ?? ''}
              onChange={e => setActiveSeq(sequences.find(s => s.id === e.target.value) ?? null)}
              className="bg-neutral-800 text-neutral-300 text-xs rounded px-1 py-0.5 border border-neutral-700"
            >
              {sequences.map(s => (
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
          )}
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs text-neutral-500">{angles.length} angles</span>
          {activeSeq && (
            <button
              onClick={handleFlatten}
              disabled={flattening}
              className="text-xs bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white px-2 py-0.5 rounded transition-colors"
            >
              {flattening ? '…' : 'Flatten →'}
            </button>
          )}
        </div>
      </div>

      {/* Error */}
      {error && (
        <div className="text-red-400 text-xs px-3 py-1 bg-red-900/20">{error}</div>
      )}

      {/* Grid */}
      <div className={`grid ${gridClass} gap-0.5 flex-1 min-h-0 p-1`}>
        {loading && (
          <div className="col-span-2 flex items-center justify-center text-neutral-500 text-xs">
            Loading sequences…
          </div>
        )}
        {!loading && angles.length === 0 && (
          <div className="col-span-2 flex items-center justify-center text-neutral-600 text-xs text-center p-4">
            No multicam sequence found.<br />Create one from the Media Browser.
          </div>
        )}
        {angles.map(angle => {
          const isActive = angle.id === activeAngleId;
          const label = angle.label ?? angle.name ?? angle.camera_name ?? 'Camera';
          return (
            <div
              key={angle.id}
              onClick={() => handleAngleSelect(angle.id)}
              className={`
                relative flex items-center justify-center bg-black cursor-pointer overflow-hidden
                border-2 transition-colors
                ${isActive ? 'border-red-500' : 'border-transparent hover:border-neutral-600'}
              `}
            >
              {angle.thumbnail_url ? (
                <img
                  src={angle.thumbnail_url}
                  alt={label}
                  className="w-full h-full object-cover"
                />
              ) : (
                <div className="w-full h-full bg-neutral-800 flex items-center justify-center">
                  <svg className="w-6 h-6 text-neutral-600" fill="currentColor" viewBox="0 0 20 20">
                    <path d="M2 6a2 2 0 012-2h6l2 2h4a2 2 0 012 2v6a2 2 0 01-2 2H4a2 2 0 01-2-2V6z" />
                  </svg>
                </div>
              )}
              <div className="absolute top-1 left-1 bg-black/60 px-1 py-0.5 rounded text-xs text-white">
                {label}
              </div>
              {isActive && (
                <div className="absolute top-1 right-1 bg-red-600 px-1 py-0.5 rounded text-xs text-white font-bold">
                  LIVE
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};
