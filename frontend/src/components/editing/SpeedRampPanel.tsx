'use client';
import { useState } from 'react';
import { errorMessage, speedRampApi } from '@/lib/api';
import { UtilityDownload } from '@/components/UtilityDownload';

const PRESETS = [0.25, 0.5, 1, 2, 4];

export function SpeedRampPanel({ mediaId, mediaPath }: { mediaId?: string; mediaPath?: string }) {
  const [speed, setSpeed] = useState(1.0);
  const [filter, setFilter] = useState<string | null>(null);
  const [downloadUrl, setDownloadUrl] = useState<string | null>(null);
  const [freezeStart, setFreezeStart] = useState(0);
  const [freezeDur, setFreezeDur] = useState(1);
  const [freezeFilter, setFreezeFilter] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function getFilter() {
    setLoading(true);
    setError(null);
    try {
      const r = await speedRampApi.getFilter(speed);
      setFilter(`Video: ${r.video_filter} | Audio: ${r.audio_filter}`);
    } catch (e: any) {
      setError(errorMessage(e, 'Speed ramp fail hua'));
    } finally {
      setLoading(false);
    }
  }

  async function applySpeed() {
    if (!mediaId && !mediaPath) {
      setError('Select a media asset first');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const r = await speedRampApi.apply({
        media_id: mediaId || undefined,
        input_path: !mediaId ? mediaPath : undefined,
        speed,
      });
      setDownloadUrl(r?.download_url ?? null);
    } catch (e: any) {
      setError(errorMessage(e, 'Speed ramp fail hua'));
    } finally {
      setLoading(false);
    }
  }

  async function getFreezeFilter() {
    setLoading(true);
    setError(null);
    try {
      const r = await speedRampApi.getFreezeFilter(freezeStart, freezeDur);
      setFreezeFilter(r?.freeze_filter ?? null);
    } catch (e: any) {
      setError(errorMessage(e, 'Speed ramp fail hua'));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Speed Ramp</h3>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <div className="space-y-2">
        <label className="text-xs text-gray-400">Speed: {speed}x</label>
        <input aria-label="Speed"
          type="range"
          min={0.1}
          max={10}
          step={0.05}
          value={speed}
          onChange={e => setSpeed(Number(e.target.value))}
          className="w-full accent-blue-500"
        />
        <div className="flex gap-1 flex-wrap">
          {PRESETS.map(p => (
            <button
              key={p}
              onClick={() => setSpeed(p)}
              className={`px-2 py-1 rounded text-xs border ${
                speed === p ? 'bg-blue-600 border-blue-500' : 'border-gray-600 hover:border-gray-400'
              }`}
            >
              {p}x
            </button>
          ))}
        </div>
        <div className="flex gap-2">
          <button
            onClick={getFilter}
            disabled={loading}
            className="flex-1 py-1.5 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-medium"
          >
            {loading ? 'Loading…' : 'Get Filter'}
          </button>
          <button
            onClick={applySpeed}
            disabled={loading || (!mediaId && !mediaPath)}
            className="flex-1 py-1.5 rounded bg-emerald-700 hover:bg-emerald-600 disabled:opacity-50 text-xs font-medium"
          >
            Apply to Media
          </button>
        </div>
        {filter && (
          <pre className="bg-gray-900 rounded p-2 text-xs text-green-400 whitespace-pre-wrap break-all">
            {filter}
          </pre>
        )}
        {downloadUrl && <UtilityDownload downloadUrl={downloadUrl} label="Speed video download karo" />}
      </div>

      <div className="border-t border-gray-700 pt-3 space-y-2">
        <p className="text-xs font-medium text-gray-300">Freeze Frame</p>
        <div className="flex gap-2">
          <div className="flex-1">
            <label className="text-xs text-gray-400">Start (s)</label>
            <input aria-label="Start"
              type="number"
              value={freezeStart}
              onChange={e => setFreezeStart(Number(e.target.value))}
              className="w-full mt-1 bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs"
            />
          </div>
          <div className="flex-1">
            <label className="text-xs text-gray-400">Duration (s)</label>
            <input aria-label="Duration"
              type="number"
              value={freezeDur}
              min={0.1}
              max={30}
              onChange={e => setFreezeDur(Number(e.target.value))}
              className="w-full mt-1 bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs"
            />
          </div>
        </div>
        <button
          onClick={getFreezeFilter}
          disabled={loading}
          className="w-full py-1.5 rounded bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-xs font-medium"
        >
          Get Freeze Filter
        </button>
        {freezeFilter && (
          <pre className="bg-gray-900 rounded p-2 text-xs text-green-400 whitespace-pre-wrap break-all">
            {freezeFilter}
          </pre>
        )}
      </div>
    </div>
  );
}
