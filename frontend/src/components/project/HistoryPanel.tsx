'use client';

import React, { useState, useEffect, useCallback } from 'react';
import { History, Save, RotateCcw, Edit2, Check, X, AlertCircle, Clock, Loader2 } from 'lucide-react';
import { versionsApi } from '@/lib/api';
import { useFocusTrap } from '@/lib/useFocusTrap';

export interface Version {
  version_id: string;
  version_number: number;
  created_at: string;
  label?: string;
  user_instruction?: string;
  ai_decision?: string;
  timeline_id?: string;
}

export interface HistoryPanelProps {
  projectId: string;
  timelineId?: string;
  onTimelineRefresh?: () => void | Promise<void>;
}

export const HistoryPanel: React.FC<HistoryPanelProps> = ({
  projectId,
  timelineId,
  onTimelineRefresh,
}) => {
  const [versions, setVersions] = useState<Version[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [restoringId, setRestoringId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [snapshotLabel, setSnapshotLabel] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState('');
  const [confirmVersion, setConfirmVersion] = useState<Version | null>(null);
  const confirmRef = useFocusTrap(confirmVersion !== null);

  // 1. Load versions: GET /api/v1/projects/{projectId}/versions
  const fetchVersions = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await versionsApi.list(projectId);
      const data = ((res.data || res) as Version[]) || [];
      // Sort newest first
      const sorted = [...data].sort((a, b) => {
        if (b.version_number !== a.version_number) {
          return b.version_number - a.version_number;
        }
        return new Date(b.created_at).getTime() - new Date(a.created_at).getTime();
      });
      setVersions(sorted);
    } catch (err: any) {
      console.error('Failed to load project versions:', err);
      setError(err?.response?.data?.detail || err?.message || 'Could not load project versions');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void fetchVersions();
  }, [fetchVersions]);

  // 3. "Save Snapshot" button at top:
  //    -> prompt for label (optional inline input)
  //    -> calls POST /api/v1/projects/{projectId}/versions {label, timeline_id: timelineId}
  //    -> refreshes list on success
  const handleSaveSnapshot = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!projectId) return;
    setSaving(true);
    setError(null);
    try {
      const label = snapshotLabel.trim() || `Snapshot v${(versions[0]?.version_number ?? 0) + 1}`;
      await versionsApi.create(projectId, label, timelineId || '');
      setSnapshotLabel('');
      await fetchVersions();
    } catch (err: any) {
      console.error('Failed to save snapshot:', err);
      setError(err?.response?.data?.detail || err?.message || 'Failed to save snapshot');
    } finally {
      setSaving(false);
    }
  };

  // 2. Restore button confirmation execution:
  //    POST /api/v1/projects/{projectId}/versions/{versionId}/restore
  //    on success: trigger timeline refresh
  const executeRestore = async (version: Version) => {
    setRestoringId(version.version_id);
    setError(null);
    try {
      await versionsApi.restore(projectId, version.version_id);
      setConfirmVersion(null);
      if (onTimelineRefresh) {
        await onTimelineRefresh();
      } else {
        window.location.reload();
      }
    } catch (err: any) {
      console.error('Failed to restore version:', err);
      setError(err?.response?.data?.detail || err?.message || 'Failed to restore version');
    } finally {
      setRestoringId(null);
    }
  };

  // Start inline editing of label
  const startEditing = (version: Version) => {
    setEditingId(version.version_id);
    setEditingText(version.label || version.user_instruction || `Version ${version.version_number}`);
  };

  const saveInlineLabel = async (versionId: string) => {
    const trimmed = editingText.trim();
    if (!trimmed) {
      setEditingId(null);
      return;
    }
    setError(null);
    try {
      await versionsApi.updateLabel(projectId, versionId, trimmed);
      setVersions((prev) =>
        prev.map((v) =>
          v.version_id === versionId
            ? { ...v, label: trimmed, user_instruction: trimmed }
            : v
        )
      );
      setEditingId(null);
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Failed to update version label');
    }
  };

  const cancelInlineEditing = () => {
    setEditingId(null);
    setEditingText('');
  };

  const formatDate = (isoString?: string) => {
    if (!isoString) return 'Just now';
    try {
      const d = new Date(isoString);
      return d.toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      });
    } catch {
      return isoString;
    }
  };

  return (
    <div className="flex flex-col h-full w-full bg-neutral-900 text-neutral-200 border border-neutral-800 rounded-lg overflow-hidden select-none">
      {/* Header */}
      <div className="p-3 bg-neutral-950 border-b border-neutral-800 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <History className="w-4 h-4 text-blue-400" />
          <h2 className="text-xs font-semibold uppercase tracking-wider text-neutral-300">
            Project Versions
          </h2>
        </div>
        <span className="text-[11px] font-mono text-neutral-400">
          {versions.length} {versions.length === 1 ? 'snapshot' : 'snapshots'}
        </span>
      </div>

      {/* Snapshot Save Form */}
      <div className="p-3 border-b border-neutral-800 bg-neutral-900/50">
        <form onSubmit={handleSaveSnapshot} className="flex gap-2">
          <input
            type="text"
            value={snapshotLabel}
            onChange={(e) => setSnapshotLabel(e.target.value)}
            aria-label="Snapshot label (optional)"
            placeholder="Snapshot label (optional)..."
            disabled={saving}
            className="flex-1 bg-neutral-800 border border-neutral-700 rounded px-2.5 py-1.5 text-xs text-neutral-100 placeholder-neutral-500 focus:outline-none focus:border-blue-500"
          />
          <button
            type="submit"
            disabled={saving}
            className="flex items-center gap-1.5 bg-blue-600 hover:bg-blue-500 disabled:opacity-40 text-white px-3 py-1.5 rounded text-xs font-medium transition-colors whitespace-nowrap"
          >
            {saving ? (
              <>
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                <span>Saving…</span>
              </>
            ) : (
              <>
                <Save className="w-3.5 h-3.5" />
                <span>Save Snapshot</span>
              </>
            )}
          </button>
        </form>
      </div>

      {/* Error Notice */}
      {error && (
        <div className="flex items-center justify-between px-3 py-2 bg-red-950/40 border-b border-red-800 text-red-300 text-xs">
          <div className="flex items-center gap-2 truncate">
            <AlertCircle className="w-4 h-4 text-red-400 flex-shrink-0" />
            <span className="truncate">{error}</span>
          </div>
          <button
            onClick={() => void fetchVersions()}
            className="ml-2 px-2 py-0.5 bg-red-800 hover:bg-red-700 text-white rounded text-[11px]"
          >
            Retry
          </button>
        </div>
      )}

      {/* Confirmation Dialog Modal */}
      {confirmVersion && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <div ref={confirmRef} role="alertdialog" aria-modal="true" aria-labelledby="confirm-restore-title" aria-describedby="confirm-restore-desc" className="bg-neutral-900 border border-neutral-700 rounded-lg max-w-sm w-full p-4 shadow-2xl flex flex-col gap-3">
            <div className="flex items-start gap-3">
              <div className="p-2 bg-amber-500/10 text-amber-400 rounded-full">
                <RotateCcw className="w-5 h-5" />
              </div>
              <div className="flex-1">
                <h3 id="confirm-restore-title" className="text-sm font-semibold text-neutral-100">Confirm Restore</h3>
                <p id="confirm-restore-desc" className="mt-1 text-xs text-neutral-400 leading-relaxed">
                  Restore to version {confirmVersion.version_number}? This will overwrite current timeline.
                </p>
              </div>
            </div>
            <div className="flex justify-end gap-2 mt-2 pt-2 border-t border-neutral-800">
              <button
                onClick={() => setConfirmVersion(null)}
                disabled={restoringId !== null}
                className="px-3 py-1.5 bg-neutral-800 hover:bg-neutral-700 text-neutral-300 rounded text-xs font-medium"
              >
                Cancel
              </button>
              <button
                onClick={() => void executeRestore(confirmVersion)}
                disabled={restoringId !== null}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white rounded text-xs font-medium"
              >
                {restoringId === confirmVersion.version_id ? (
                  <>
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    <span>Restoring…</span>
                  </>
                ) : (
                  <span>Restore Version</span>
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Version List */}
      <div className="flex-1 overflow-y-auto p-3 space-y-2">
        {/* Loading Skeleton */}
        {loading && (
          <div className="space-y-2">
            {[1, 2, 3].map((n) => (
              <div
                key={n}
                className="bg-neutral-800/60 border border-neutral-700/60 rounded-lg p-3 animate-pulse space-y-2"
              >
                <div className="flex justify-between items-center">
                  <div className="h-4 bg-neutral-700 rounded w-20" />
                  <div className="h-3 bg-neutral-700 rounded w-24" />
                </div>
                <div className="h-3 bg-neutral-700/80 rounded w-3/4" />
                <div className="h-7 bg-neutral-700 rounded w-24 mt-2" />
              </div>
            ))}
          </div>
        )}

        {/* Empty State */}
        {!loading && versions.length === 0 && (
          <div className="h-48 flex flex-col items-center justify-center text-center p-6 text-neutral-400">
            <History className="w-10 h-10 mb-2 text-neutral-700" />
            <p className="font-medium text-neutral-400 text-xs">No versions saved yet</p>
            <p className="mt-1 text-[11px] text-neutral-400 max-w-xs">
              Click &quot;Save Snapshot&quot; above to capture milestone versions of your timeline.
            </p>
          </div>
        )}

        {/* Version Cards */}
        {!loading &&
          versions.map((ver) => {
            const isEditing = editingId === ver.version_id;
            const isRestoring = restoringId === ver.version_id;
            const currentLabel = ver.label || ver.user_instruction || `Snapshot #${ver.version_number}`;

            return (
              <div
                key={ver.version_id}
                className="group bg-neutral-850 hover:bg-neutral-800/90 border border-neutral-800 hover:border-neutral-700 rounded-lg p-3 transition-colors flex flex-col gap-2"
              >
                {/* Header: Version number & Timestamp */}
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5">
                    <span className="font-semibold text-xs text-blue-400 bg-blue-950/40 border border-blue-800/50 px-2 py-0.5 rounded">
                      v{ver.version_number}
                    </span>
                  </div>
                  <div className="flex items-center gap-1 text-[11px] text-neutral-400 font-mono">
                    <Clock className="w-3 h-3 text-neutral-400" />
                    <span>{formatDate(ver.created_at)}</span>
                  </div>
                </div>

                {/* Inline Editable Label */}
                <div className="min-h-[26px] flex items-center">
                  {isEditing ? (
                    <div className="flex items-center gap-1.5 w-full">
                      <input
                        type="text"
                        aria-label="Version label" value={editingText}
                        onChange={(e) => setEditingText(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') saveInlineLabel(ver.version_id);
                          if (e.key === 'Escape') cancelInlineEditing();
                        }}
                        autoFocus
                        className="flex-1 bg-neutral-800 border border-blue-500 rounded px-2 py-0.5 text-xs text-neutral-100 focus:outline-none"
                      />
                      <button
                        onClick={() => saveInlineLabel(ver.version_id)}
                        title="Save label"
                        className="p-1 text-emerald-400 hover:bg-emerald-950/50 rounded"
                      >
                        <Check className="w-3.5 h-3.5" />
                      </button>
                      <button
                        onClick={cancelInlineEditing}
                        title="Cancel" aria-label="Cancel"
                        className="p-1 text-neutral-400 hover:bg-neutral-700 rounded"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ) : (
                    <div className="flex items-center justify-between w-full group/label">
                      <span
                        className="text-xs text-neutral-200 truncate cursor-pointer hover:text-white"
                        onClick={() => startEditing(ver)}
                        title="Click to edit label"
                      >
                        {currentLabel}
                      </span>
                      <button
                        onClick={() => startEditing(ver)}
                        title="Edit label"
                        className="opacity-0 group-hover/label:opacity-100 p-1 text-neutral-400 hover:text-neutral-200 transition-opacity"
                      >
                        <Edit2 className="w-3 h-3" />
                      </button>
                    </div>
                  )}
                </div>

                {/* Actions: Restore Button */}
                <div className="pt-2 border-t border-neutral-800/80 flex items-center justify-between">
                  <span className="text-[10px] text-neutral-400 font-mono">
                    ID: {ver.version_id.slice(0, 8)}
                  </span>
                  <button
                    onClick={() => setConfirmVersion(ver)}
                    disabled={isRestoring || restoringId !== null}
                    className="flex items-center gap-1 bg-neutral-800 hover:bg-neutral-700 disabled:opacity-40 text-neutral-200 px-2.5 py-1 rounded text-xs transition-colors border border-neutral-700 hover:border-neutral-600"
                  >
                    {isRestoring ? (
                      <>
                        <Loader2 className="w-3 h-3 animate-spin" />
                        <span>Restoring…</span>
                      </>
                    ) : (
                      <>
                        <RotateCcw className="w-3 h-3" />
                        <span>Restore</span>
                      </>
                    )}
                  </button>
                </div>
              </div>
            );
          })}
      </div>
    </div>
  );
};
