'use client';

import React, { useState, useEffect, useCallback } from 'react';
import { mediaManagementApi } from '@/lib/api';
import { MediaAsset } from '@/types';

interface BinItem {
  id: string;
  name: string;
  parent_id: string | null;
  media_ids: string[];
}

interface ProjectBinProps {
  projectId: string;
  media: MediaAsset[];
  selectedMediaId?: string;
  onSelectMedia?: (id: string) => void;
}

export const ProjectBin: React.FC<ProjectBinProps> = ({
  projectId,
  media,
  selectedMediaId,
  onSelectMedia,
}) => {
  const [bins, setBins] = useState<BinItem[]>([]);
  const [tagsByAsset, setTagsByAsset] = useState<Record<string, string[]>>({});
  const [markersByAsset, setMarkersByAsset] = useState<Record<string, any[]>>({});
  const [newBinName, setNewBinName] = useState('');
  const [newTag, setNewTag] = useState('');
  const [newMarkerName, setNewMarkerName] = useState('');
  const [newMarkerTime, setNewMarkerTime] = useState(0);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadOverview = useCallback(async () => {
    if (!projectId) return;
    try {
      const data = await mediaManagementApi.getOverview(projectId);
      setBins(data?.bins || []);
      setTagsByAsset(data?.tags_by_asset || {});
      setMarkersByAsset(data?.markers_by_asset || {});
    } catch (e: any) {
      setBins([]);
      setError(e?.response?.data?.detail ?? e?.message ?? 'Could not load bins.');
    }
  }, [projectId]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const run = async (action: () => Promise<void>, fallback: string) => {
    setError('');
    try {
      await action();
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? fallback);
    }
  };

  const handleCreateBin = async () => {
    if (!newBinName.trim()) return;
    setBusy(true);
    try {
      await run(async () => {
        const created = await mediaManagementApi.createBin(projectId, newBinName.trim());
        setNewBinName('');
        setExpanded((prev) => ({ ...prev, [created.id]: true }));
        await loadOverview();
      }, 'Could not create bin.');
    } finally {
      setBusy(false);
    }
  };

  const handleAssignSelected = async (binId: string) => {
    if (!selectedMediaId) return;
    await run(async () => {
      await mediaManagementApi.assignAsset(projectId, binId, selectedMediaId);
      await loadOverview();
    }, 'Could not assign asset to bin.');
  };

  const handleAddTag = async () => {
    if (!selectedMediaId || !newTag.trim()) return;
    await run(async () => {
      await mediaManagementApi.addTag(selectedMediaId, newTag.trim());
      setNewTag('');
      await loadOverview();
    }, 'Could not add tag.');
  };

  const handleRemoveTag = async (tag: string) => {
    if (!selectedMediaId) return;
    await run(async () => {
      await mediaManagementApi.removeTag(selectedMediaId, tag);
      await loadOverview();
    }, 'Could not remove tag.');
  };

  const handleAddMarker = async () => {
    if (!selectedMediaId || !newMarkerName.trim()) return;
    await run(async () => {
      await mediaManagementApi.addMarker(selectedMediaId, Number(newMarkerTime) || 0, newMarkerName.trim());
      setNewMarkerName('');
      await loadOverview();
    }, 'Could not add marker.');
  };

  const assetById = Object.fromEntries(media.map((m) => [m.id, m]));
  const activeTags = selectedMediaId ? tagsByAsset[selectedMediaId] || [] : [];
  const activeMarkers = selectedMediaId ? markersByAsset[selectedMediaId] || [] : [];

  return (
    <div className="flex flex-col h-full bg-neutral-900 border-t border-neutral-800 text-neutral-200 select-none">
      <div className="p-2.5 border-b border-neutral-800 flex items-center gap-1.5 bg-neutral-950">
        <input
          type="text"
          value={newBinName}
          onChange={(e) => setNewBinName(e.target.value)}
          aria-label="New bin name" placeholder="New bin name…"
          className="flex-1 bg-neutral-800 text-xs rounded px-2 py-1 text-white outline-none border border-neutral-700"
        />
        <button
          onClick={() => void handleCreateBin()}
          disabled={busy || !newBinName.trim()}
          className="bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white px-2 py-1 text-xs rounded"
        >
          + Bin
        </button>
      </div>

      {error && <p className="px-2.5 pt-2 text-[11px] text-rose-400" role="alert">{error}</p>}
      <div className="flex-1 overflow-y-auto py-2 px-1 space-y-1">
        {bins.length === 0 && (
          <div className="text-xs text-neutral-400 p-3 text-center">
            No bins yet. Create a bin above to organize project footage.
          </div>
        )}
        {bins.map((bin) => {
          const isOpen = expanded[bin.id] ?? true;
          return (
            <div key={bin.id} className="w-full">
              <div className="flex items-center justify-between py-1 px-2 hover:bg-neutral-800 rounded text-xs">
                <button
                  className="flex items-center gap-1.5 text-left flex-1 truncate"
                  onClick={() => setExpanded((prev) => ({ ...prev, [bin.id]: !isOpen }))}
                >
                  <span>{isOpen ? '▼' : '▶'}</span>
                  <span>📁 {bin.name}</span>
                  <span className="text-neutral-400">({bin.media_ids.length})</span>
                </button>
                {selectedMediaId && (
                  <button
                    onClick={() => void handleAssignSelected(bin.id)}
                    className="text-[10px] text-blue-400 hover:text-blue-300 px-1"
                    title="Add selected asset to bin"
                  >
                    + Assign
                  </button>
                )}
              </div>
              {isOpen && (
                <div className="pl-5 space-y-0.5">
                  {bin.media_ids.map((mid) => {
                    const asset = assetById[mid];
                    if (!asset) return null;
                    return (
                      <div
                        key={mid}
                        className={`flex items-center justify-between py-1 px-2 rounded cursor-pointer text-xs ${
                          selectedMediaId === mid ? 'bg-neutral-700 text-white' : 'text-neutral-400 hover:bg-neutral-800'
                        }`}
                        onClick={() => onSelectMedia?.(mid)}
                      >
                        <span className="truncate">📄 {asset.original_filename}</span>
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            void run(async () => { await mediaManagementApi.removeAsset(projectId, bin.id, mid); await loadOverview(); }, 'Could not remove asset from bin.');
                          }}
                          className="text-neutral-400 hover:text-rose-400 ml-1"
                          title="Remove from bin"
                        >
                          ×
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {selectedMediaId && assetById[selectedMediaId] && (
        <div className="p-2.5 border-t border-neutral-800 bg-neutral-950 space-y-2.5 text-xs">
          <div className="font-semibold text-neutral-300 truncate">
            {assetById[selectedMediaId].original_filename}
          </div>

          <div className="space-y-1">
            <div className="flex flex-wrap gap-1">
              {activeTags.map((tag) => (
                <span
                  key={tag}
                  className="inline-flex items-center gap-1 bg-neutral-800 border border-neutral-700 px-1.5 py-0.5 rounded text-[11px]"
                >
                  #{tag}
                  <button onClick={() => void handleRemoveTag(tag)} className="text-neutral-400 hover:text-rose-400">
                    ×
                  </button>
                </span>
              ))}
            </div>
            <div className="flex gap-1">
              <input
                type="text"
                value={newTag}
                onChange={(e) => setNewTag(e.target.value)}
                aria-label="Add tag" placeholder="Add tag…"
                className="flex-1 bg-neutral-800 rounded px-2 py-1 text-xs outline-none border border-neutral-700"
              />
              <button
                onClick={() => void handleAddTag()}
                className="bg-neutral-700 hover:bg-neutral-600 px-2 py-1 rounded text-xs"
              >
                Tag
              </button>
            </div>
          </div>

          <div className="space-y-1">
            <div className="text-[11px] text-neutral-400">Markers ({activeMarkers.length})</div>
            <div className="flex gap-1">
              <input
                type="number"
                min={0}
                step="0.5"
                aria-label="Marker time (seconds)" value={newMarkerTime}
                onChange={(e) => setNewMarkerTime(Number(e.target.value))}
                className="w-16 bg-neutral-800 rounded px-1.5 py-1 text-xs outline-none border border-neutral-700"
              />
              <input
                type="text"
                value={newMarkerName}
                onChange={(e) => setNewMarkerName(e.target.value)}
                aria-label="Marker note" placeholder="Marker note…"
                className="flex-1 bg-neutral-800 rounded px-2 py-1 text-xs outline-none border border-neutral-700"
              />
              <button
                onClick={() => void handleAddMarker()}
                className="bg-neutral-700 hover:bg-neutral-600 px-2 py-1 rounded text-xs"
              >
                +
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
