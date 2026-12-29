'use client';

import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Loader2, RefreshCw, Scissors, Camera, AlertCircle } from 'lucide-react';
import { errorMessage, multicamApi } from '@/lib/api';
import type { MediaAsset } from '@/types';

export interface Angle {
  id: string;
  sequence_id?: string;
  media_id?: string;
  media_asset_id?: string;
  label?: string;
  name?: string;
  camera_name?: string;
  sync_offset?: number;
  offset_seconds?: number;
  thumbnail_url?: string;
}

export interface MulticamCut {
  angle_id: string;
  at_time: number;
}

export interface MulticamSequence {
  id: string;
  name: string;
  project_id?: string;
  active_angle_id?: string | null;
  angles: Angle[];
  cuts?: MulticamCut[];
}

export interface AngleViewerProps {
  sequenceId?: string;
  projectId: string;
  timelineId?: string;
  currentTime?: number;
  media?: MediaAsset[];
  gridType?: '2x2' | '3x3';
  onFlattenToTimeline?: () => void;
  onFlatten?: () => void;
}

export const AngleViewer: React.FC<AngleViewerProps> = ({
  sequenceId: propSequenceId,
  projectId,
  timelineId,
  currentTime = 0,
  media = [],
  gridType = '2x2',
  onFlattenToTimeline,
  onFlatten,
}) => {
  const [sequences, setSequences] = useState<MulticamSequence[]>([]);
  const [selectedSeqId, setSelectedSeqId] = useState<string | null>(propSequenceId ?? null);
  const [sequenceDetail, setSequenceDetail] = useState<MulticamSequence | null>(null);
  const [loading, setLoading] = useState(false);
  const [flattening, setFlattening] = useState(false);
  const [cuttingAngleId, setCuttingAngleId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [createName, setCreateName] = useState('Multicam sequence');
  const [createIds, setCreateIds] = useState<string[]>([]);
  const [creating, setCreating] = useState(false);
  const videoMedia = media.filter(m => m.media_type === 'video');

  const handleCreate = async () => {
    if (createIds.length < 2) {
      setError('Multicam ke liye kam se kam 2 video angle chuno.');
      return;
    }
    setCreating(true); setError(null);
    try {
      const res = await multicamApi.createSequence({
        project_id: projectId,
        name: createName.trim() || 'Multicam sequence',
        angles: createIds.map((id, i) => ({
          media_asset_id: id,
          name: videoMedia.find(m => m.id === id)?.original_filename || `Angle ${i + 1}`,
          camera_name: `Camera ${i + 1}`,
          sync_offset: 0,
        })),
        sync_method: 'manual',
      });
      const created = (res.data || res) as MulticamSequence;
      setShowCreate(false);
      setCreateIds([]);
      if (created?.id) {
        setSequences(prev => [created, ...prev]);
        setSelectedSeqId(created.id);
        await loadSequenceDetail(created.id);
      } else {
        await loadSequences();
      }
    } catch (err) {
      setError(errorMessage(err, 'Multicam sequence nahi bani'));
    } finally {
      setCreating(false);
    }
  };

  // Sync prop changes into local selected sequence ID
  useEffect(() => {
    if (propSequenceId) {
      setSelectedSeqId(propSequenceId);
    }
  }, [propSequenceId]);

  // Load detail for a specific sequence
  const loadSequenceDetail = useCallback(async (seqId: string) => {
    if (!seqId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await multicamApi.getDetail(seqId);
      const detail = (res.data || res) as MulticamSequence;
      setSequenceDetail(detail);
    } catch (err: any) {
      console.error('Failed to load multicam sequence detail:', err);
      setError(err?.response?.data?.detail || err?.message || 'Could not load multicam detail');
    } finally {
      setLoading(false);
    }
  }, []);

  // 1. On mount / projectId change: GET /api/v1/multicam/sequences/{projectId} to load sequences
  const loadSequences = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await multicamApi.listSequences(projectId);
      const list = ((res.data || res) as MulticamSequence[]) || [];
      setSequences(list);

      const targetId = propSequenceId && list.some(s => s.id === propSequenceId)
        ? propSequenceId
        : (selectedSeqId && list.some(s => s.id === selectedSeqId) ? selectedSeqId : (list[0]?.id ?? null));

      setSelectedSeqId(targetId);

      if (targetId) {
        // 2. GET /api/v1/multicam/sequences/{sequenceId}/detail to load angles + cuts
        const detailRes = await multicamApi.getDetail(targetId);
        setSequenceDetail((detailRes.data || detailRes) as MulticamSequence);
      } else {
        setSequenceDetail(null);
      }
    } catch (err: any) {
      console.error('Failed to load multicam sequences:', err);
      setError(err?.response?.data?.detail || err?.message || 'Could not load multicam sequences');
    } finally {
      setLoading(false);
    }
  }, [projectId, propSequenceId, selectedSeqId]);

  useEffect(() => {
    void loadSequences();
  }, [loadSequences]);

  // When selectedSeqId changes directly by user dropdown
  const handleSelectSequence = (seqId: string) => {
    setSelectedSeqId(seqId);
    void loadSequenceDetail(seqId);
  };

  const angles = useMemo(() => sequenceDetail?.angles || [], [sequenceDetail?.angles]);
  const cuts = useMemo(() => sequenceDetail?.cuts || [], [sequenceDetail?.cuts]);

  // 5. Active angle = green border (based on current playhead time vs cuts)
  const activeAngleId = useMemo(() => {
    if (!cuts || cuts.length === 0) {
      return sequenceDetail?.active_angle_id || angles[0]?.id || null;
    }
    const sorted = [...cuts].sort((a, b) => a.at_time - b.at_time);
    const activeCut = sorted.filter(c => c.at_time <= currentTime).pop();
    if (activeCut) {
      return activeCut.angle_id;
    }
    return sequenceDetail?.active_angle_id || angles[0]?.id || null;
  }, [cuts, currentTime, sequenceDetail?.active_angle_id, angles]);

  // 6. Click on angle card at current time -> calls POST /api/v1/multicam/sequences/{sequenceId}/cut
  const handleAngleSelect = async (angleId: string) => {
    if (!selectedSeqId) return;
    setCuttingAngleId(angleId);
    setError(null);
    try {
      const res = await multicamApi.cutToAngle(selectedSeqId, angleId, currentTime);
      const data = res.data || res;
      if (data?.cuts) {
        setSequenceDetail(prev => prev ? { ...prev, cuts: data.cuts, active_angle_id: angleId } : null);
      } else {
        // Reload detail
        const detailRes = await multicamApi.getDetail(selectedSeqId);
        setSequenceDetail((detailRes.data || detailRes) as MulticamSequence);
      }
    } catch (err: any) {
      console.error('Failed to record angle cut:', err);
      setError(err?.response?.data?.detail || err?.message || 'Failed to record angle cut');
    } finally {
      setCuttingAngleId(null);
    }
  };

  // 7. "Flatten to Timeline" button -> POST /api/v1/multicam/sequences/{sequenceId}/flatten {timeline_id}
  const handleFlatten = async () => {
    if (!selectedSeqId) return;
    if (!timelineId) {
      setError('Flatten ke liye pehle ek timeline select/banao.');
      return;
    }
    setFlattening(true);
    setError(null);
    try {
      await multicamApi.flatten(selectedSeqId, timelineId || '');
      if (onFlattenToTimeline) onFlattenToTimeline();
      if (onFlatten) onFlatten();
    } catch (err: any) {
      console.error('Failed to flatten multicam sequence:', err);
      setError(err?.response?.data?.detail || err?.message || 'Failed to flatten multicam sequence');
    } finally {
      setFlattening(false);
    }
  };

  const gridClass = gridType === '2x2' ? 'grid-cols-2' : 'grid-cols-3';

  return (
    <div className="flex flex-col h-full w-full bg-neutral-900 text-neutral-100 border border-neutral-800 rounded-lg overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-3 py-2 bg-neutral-950 border-b border-neutral-800">
        <div className="flex items-center gap-2">
          <div className="flex items-center gap-1.5">
            <Camera className="w-4 h-4 text-emerald-400" />
            <h2 className="text-xs font-semibold uppercase tracking-wider text-neutral-300">
              Multicam Viewer
            </h2>
          </div>
          {sequences.length > 1 && (
            <select
              aria-label="Multicam sequence" value={selectedSeqId ?? ''}
              onChange={e => handleSelectSequence(e.target.value)}
              className="bg-neutral-800 text-neutral-300 text-xs rounded px-2 py-0.5 border border-neutral-700 focus:outline-none focus:border-emerald-500"
            >
              {sequences.map(s => (
                <option key={s.id} value={s.id}>
                  {s.name || `Sequence ${s.id.slice(0, 6)}`}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex items-center gap-2">
          <span className="text-xs text-neutral-400 font-mono">
            {angles.length} {angles.length === 1 ? 'angle' : 'angles'}
          </span>
          <button
            onClick={() => {
              if (selectedSeqId) {
                void loadSequenceDetail(selectedSeqId);
              } else {
                void loadSequences();
              }
            }}
            disabled={loading}
            title="Refresh Multicam"
            className="p-1 text-neutral-400 hover:text-neutral-200 disabled:opacity-40 rounded"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
          {selectedSeqId && (
            <button
              onClick={handleFlatten}
              disabled={flattening || loading || angles.length === 0}
              className="flex items-center gap-1 text-xs bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-medium px-2.5 py-1 rounded transition-colors"
            >
              {flattening ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  <span>Flattening…</span>
                </>
              ) : (
                <>
                  <Scissors className="w-3.5 h-3.5" />
                  <span>Flatten to Timeline</span>
                </>
              )}
            </button>
          )}
        </div>
      </div>

      <div className="px-3 py-2 border-b border-neutral-800">
        <button type="button" className="text-xs bg-emerald-600 hover:bg-emerald-500 text-white font-medium px-2.5 py-1 rounded"
          onClick={() => setShowCreate(v => !v)} aria-expanded={showCreate}>
          {showCreate ? 'Create band karo' : '+ Multicam sequence banao'}
        </button>
        {showCreate && (
          <div className="mt-2 space-y-2 text-xs">
            <input aria-label="Sequence name" value={createName}
              onChange={e => setCreateName(e.target.value)}
              className="w-full bg-neutral-800 border border-neutral-700 rounded px-2 py-1" />
            {videoMedia.length === 0 ? (
              <p className="text-neutral-400">Pehle media bin me kam se kam 2 video upload karo.</p>
            ) : videoMedia.map(m => (
              <label key={m.id} className="flex items-center gap-2">
                <input type="checkbox" checked={createIds.includes(m.id)}
                  onChange={e => setCreateIds(cur => e.target.checked
                    ? [...cur, m.id] : cur.filter(id => id !== m.id))} />
                <span className="truncate">{m.original_filename}</span>
              </label>
            ))}
            <button type="button" disabled={creating || createIds.length < 2}
              onClick={() => void handleCreate()}
              className="bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white font-medium px-2.5 py-1 rounded">
              {creating ? 'Ban raha hai…' : `Sequence banao (${createIds.length} angle)`}
            </button>
            <p className="text-neutral-500">Sync offset abhi 0 hai (manual); angle click playhead time par cut lagayega ({currentTime.toFixed(1)}s).</p>
          </div>
        )}
      </div>

      {/* Error state with retry */}
      {error && (
        <div className="flex items-center justify-between px-3 py-2 bg-red-950/40 border-b border-red-800 text-red-300 text-xs">
          <div className="flex items-center gap-2 truncate">
            <AlertCircle className="w-4 h-4 text-red-400 flex-shrink-0" />
            <span className="truncate">{error}</span>
          </div>
          <button
            onClick={() => {
              if (selectedSeqId) void loadSequenceDetail(selectedSeqId);
              else void loadSequences();
            }}
            className="ml-2 px-2 py-0.5 bg-red-800 hover:bg-red-700 text-white rounded text-[11px] whitespace-nowrap"
          >
            Retry
          </button>
        </div>
      )}

      {/* Main Grid Content */}
      <div className="relative flex-1 min-h-[220px] p-2 overflow-y-auto">
        {loading && angles.length === 0 ? (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-neutral-900/80 text-neutral-400 text-xs">
            <Loader2 className="w-6 h-6 animate-spin text-emerald-400" />
            <span>Loading multicam angles…</span>
          </div>
        ) : angles.length === 0 ? (
          <div className="h-full flex flex-col items-center justify-center text-center p-6 text-neutral-400 text-xs">
            <Camera className="w-10 h-10 mb-2 text-neutral-700" />
            <p className="font-medium text-neutral-400">No multicam sequences found</p>
            <p className="mt-1 text-neutral-400">
              Upar "+ Multicam sequence banao" se 2+ video angle chuno, phir yahan angle click karke cut lagao.
            </p>
          </div>
        ) : (
          <div className={`grid ${gridClass} gap-2 h-full`}>
            {angles.map((angle) => {
              const isActive = angle.id === activeAngleId;
              const isCutting = cuttingAngleId === angle.id;
              const label = angle.label || angle.name || angle.camera_name || 'Camera';
              const rawMediaId = angle.media_id || angle.media_asset_id || '';
              const truncatedMediaId = rawMediaId ? rawMediaId.slice(0, 8) : 'unknown';
              const syncOffset = angle.sync_offset ?? angle.offset_seconds ?? 0;

              return (
                <div
                  key={angle.id}
                  onClick={() => void handleAngleSelect(angle.id)}
                  role="button"
                  tabIndex={0}
                  aria-pressed={isActive}
                  aria-label={`Select camera angle ${label}${isActive ? ' (active)' : ''}`}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      void handleAngleSelect(angle.id);
                    }
                  }}
                  className={`
                    group relative flex flex-col justify-between bg-black cursor-pointer rounded overflow-hidden select-none
                    transition-all duration-150
                    ${isActive
                      ? 'border-2 border-green-500 shadow-[0_0_12px_rgba(34,197,94,0.35)] ring-1 ring-green-400'
                      : 'border-2 border-neutral-800 hover:border-neutral-600'}
                  `}
                >
                  {/* Thumbnail or Black Placeholder */}
                  <div className="relative w-full aspect-video bg-black flex items-center justify-center overflow-hidden">
                    {angle.thumbnail_url ? (
                      <img loading="lazy" decoding="async"
                        src={angle.thumbnail_url}
                        alt={label}
                        className="w-full h-full object-cover"
                      />
                    ) : (
                      <div className="w-full h-full bg-neutral-950 flex flex-col items-center justify-center text-neutral-700">
                        <Camera className="w-8 h-8 mb-1 text-neutral-700 group-hover:text-neutral-400 transition-colors" />
                        <span className="text-[10px] uppercase font-mono tracking-wider">Video Angle</span>
                      </div>
                    )}

                    {/* Active LIVE badge */}
                    {isActive && (
                      <div className="absolute top-1.5 right-1.5 flex items-center gap-1 bg-green-600/90 text-white text-[10px] font-bold px-1.5 py-0.5 rounded shadow">
                        <span className="w-1.5 h-1.5 rounded-full bg-white animate-pulse" />
                        ACTIVE
                      </div>
                    )}

                    {/* Cutting indicator overlay */}
                    {isCutting && (
                      <div className="absolute inset-0 bg-black/60 flex items-center justify-center gap-1 text-white text-xs font-semibold">
                        <Loader2 className="w-4 h-4 animate-spin text-green-400" />
                        <span>Cutting…</span>
                      </div>
                    )}
                  </div>

                  {/* Angle Card Metadata footer: label, media_id (truncated), sync_offset */}
                  <div className="flex items-center justify-between p-2 bg-neutral-950 border-t border-neutral-800 text-xs">
                    <div className="flex flex-col min-w-0">
                      <span className="font-semibold text-neutral-200 truncate" title={label}>
                        {label}
                      </span>
                      <span className="text-[10px] font-mono text-neutral-400 truncate" title={rawMediaId}>
                        ID: {truncatedMediaId}
                      </span>
                    </div>
                    <div className="flex flex-col items-end flex-shrink-0 ml-2">
                      <span className="text-[10px] font-mono text-neutral-400">
                        Sync: {syncOffset >= 0 ? `+${syncOffset.toFixed(2)}s` : `${syncOffset.toFixed(2)}s`}
                      </span>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
