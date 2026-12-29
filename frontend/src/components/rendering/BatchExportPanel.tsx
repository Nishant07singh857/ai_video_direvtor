'use client';
import { useEffect, useState } from 'react';
import { batchExportApi, errorMessage } from '@/lib/api';
import { UtilityDownload } from '@/components/UtilityDownload';

const PRESET_LABELS: Record<string, string> = {
  youtube_1080p: 'YouTube 1080p',
  instagram_reels: 'Instagram Reels',
  tiktok: 'TikTok',
  twitter: 'Twitter / X',
  podcast_audio: 'Podcast (Audio Only)',
};

export function BatchExportPanel({
  projectId,
  selectedMediaId,
}: {
  projectId: string;
  selectedMediaId?: string;
}) {
  const [presets, setPresets] = useState<string[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set(['youtube_1080p']));
  const [jobs, setJobs] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setLoading(true);
    batchExportApi.getPresets()
      .then(r => setPresets(r?.presets ?? []))
      .catch(e => setError(errorMessage(e, 'Batch export fail hua')))
      .finally(() => setLoading(false));
  }, []);

  function toggle(p: string) {
    setSelected(prev => {
      const n = new Set(prev);
      n.has(p) ? n.delete(p) : n.add(p);
      return n;
    });
  }

  async function startExport() {
    if (!selected.size) return;
    setStarting(true);
    setError(null);
    try {
      const r = await batchExportApi.startAndWait(projectId, Array.from(selected), selectedMediaId || undefined);
      setJobs(r?.results ?? []);
    } catch (e: any) {
      setError(errorMessage(e, 'Batch export fail hua'));
    } finally {
      setStarting(false);
    }
  }

  if (loading) return <div className="p-4 text-sm text-gray-400">Loading presets…</div>;

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Batch Export</h3>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <div className="space-y-2">
        {(presets.length ? presets : Object.keys(PRESET_LABELS)).map(p => (
          <label key={p} className="flex items-center gap-2 cursor-pointer hover:text-white">
            <input
              type="checkbox"
              checked={selected.has(p)}
              onChange={() => toggle(p)}
              className="accent-blue-500 w-4 h-4"
            />
            <span className="text-xs">{PRESET_LABELS[p] ?? p}</span>
          </label>
        ))}
      </div>

      <button
        onClick={startExport}
        disabled={starting || !selected.size}
        className="w-full py-2 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-semibold"
      >
        {starting ? 'Starting…' : `Export ${selected.size} Format${selected.size !== 1 ? 's' : ''}`}
      </button>

      {jobs.length > 0 && (
        <div className="space-y-2">
          <p className="text-xs text-gray-400 font-medium">Export Results</p>
          {jobs.map((j, i) => {
            const ok = j.success ?? j.status === 'done';
            return (
              <div key={i} className="bg-gray-800 rounded p-2 text-xs space-y-1">
                <div className="flex justify-between">
                  <span>{PRESET_LABELS[j.preset] ?? j.preset}</span>
                  <span className={`px-1.5 rounded text-xs ${ok ? 'bg-green-700' : 'bg-red-700'}`}>
                    {ok ? 'done' : 'error'}
                  </span>
                </div>
                {ok && <UtilityDownload downloadUrl={j.download_url} label="Download karo" />}
                {j.error && <p className="text-red-400 truncate">{j.error}</p>}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
