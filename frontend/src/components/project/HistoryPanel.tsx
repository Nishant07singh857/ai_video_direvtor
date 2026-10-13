'use client';
import React, { useState, useEffect, useCallback } from 'react';
import { projectVersionsApi } from '@/lib/api';

interface Version {
  version_id: string;
  version_number: number;
  created_at: string;
  user_instruction?: string;
  ai_decision?: string;
}

interface HistoryPanelProps {
  projectId: string;
}

export const HistoryPanel: React.FC<HistoryPanelProps> = ({ projectId }) => {
  const [versions, setVersions] = useState<Version[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [restoring, setRestoring] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [instruction, setInstruction] = useState('');

  const fetchVersions = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await projectVersionsApi.listVersions(projectId);
      setVersions((res.data as Version[]).reverse()); // newest first
    } catch {
      setError('Could not load versions');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { fetchVersions(); }, [fetchVersions]);

  const handleSaveVersion = async () => {
    if (!projectId) return;
    setSaving(true);
    try {
      await projectVersionsApi.createVersion(projectId, {
        user_instruction: instruction || undefined,
      });
      setInstruction('');
      await fetchVersions();
    } catch {
      setError('Failed to save version');
    } finally {
      setSaving(false);
    }
  };

  const handleRestore = async (versionId: string) => {
    if (!confirm('Restore this version? Current unsaved changes will be lost.')) return;
    setRestoring(versionId);
    try {
      await projectVersionsApi.restoreVersion(projectId, versionId);
      window.location.reload(); // reload editor with restored timeline
    } catch {
      setError('Failed to restore version');
    } finally {
      setRestoring(null);
    }
  };

  const formatDate = (iso: string) => {
    const d = new Date(iso);
    return d.toLocaleString(undefined, {
      month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
    });
  };

  return (
    <div className="flex flex-col h-full bg-neutral-900 text-neutral-300 text-sm border-l border-neutral-800">
      {/* Header */}
      <div className="p-3 border-b border-neutral-800">
        <h2 className="text-white font-semibold uppercase tracking-wider text-xs mb-2">
          History &amp; Versions
        </h2>
        <div className="flex gap-2">
          <input
            type="text"
            value={instruction}
            onChange={e => setInstruction(e.target.value)}
            placeholder="Note (optional)..."
            className="flex-1 bg-neutral-800 border border-neutral-700 rounded px-2 py-1 text-xs text-neutral-200 focus:outline-none focus:border-blue-500"
          />
          <button
            onClick={handleSaveVersion}
            disabled={saving}
            className="bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white px-2 py-1 rounded text-xs transition-colors whitespace-nowrap"
          >
            {saving ? '...' : 'Save Version'}
          </button>
        </div>
      </div>

      {/* List */}
      <div className="flex-1 overflow-y-auto p-2 flex flex-col gap-2">
        {loading && (
          <div className="text-neutral-500 text-xs text-center py-4">Loading…</div>
        )}
        {error && (
          <div className="text-red-400 text-xs px-2">{error}</div>
        )}
        {!loading && versions.length === 0 && (
          <div className="text-neutral-600 text-xs text-center py-4">
            No saved versions yet. Click "Save Version" to create a snapshot.
          </div>
        )}
        {versions.map(ver => (
          <div
            key={ver.version_id}
            className="bg-neutral-800 border border-neutral-700 rounded p-2 flex flex-col gap-1"
          >
            <div className="flex justify-between items-center">
              <span className="text-white font-medium text-xs">v{ver.version_number}</span>
              <span className="text-neutral-500 text-xs">{formatDate(ver.created_at)}</span>
            </div>
            {ver.user_instruction && (
              <p className="text-neutral-400 text-xs truncate">{ver.user_instruction}</p>
            )}
            <button
              onClick={() => handleRestore(ver.version_id)}
              disabled={restoring === ver.version_id}
              className="mt-1 bg-neutral-700 hover:bg-neutral-600 disabled:opacity-50 text-white py-1 px-2 rounded text-xs transition-colors"
            >
              {restoring === ver.version_id ? 'Restoring…' : 'Restore'}
            </button>
          </div>
        ))}
      </div>
    </div>
  );
};
