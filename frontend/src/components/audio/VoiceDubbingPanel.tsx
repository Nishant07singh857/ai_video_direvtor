'use client';
import { useState } from 'react';
import { voiceDubbingApi } from '@/lib/api';

export function VoiceDubbingPanel({ videoPath }: { videoPath?: string }) {
  const [vp, setVp] = useState(videoPath ?? '');
  const [ap, setAp] = useState('');
  const [keepVol, setKeepVol] = useState(0.0);
  const [newVol, setNewVol] = useState(1.0);
  const [result, setResult] = useState<Record<string, string | null>>({});
  const [loading, setLoading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(label: string, fn: () => Promise<{ output_path: string; status: string }>) {
    setLoading(label); setError(null);
    try {
      const r = await fn();
      setResult(prev => ({ ...prev, [label]: r.output_path }));
    } catch (e: any) { setError(e.message); }
    finally { setLoading(null); }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Voice Dubbing</h3>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <div className="space-y-1">
        <label className="text-xs text-gray-400">Video Path</label>
        <input value={vp} onChange={e => setVp(e.target.value)} placeholder="media_storage/video.mp4"
          className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1.5 text-xs" />
      </div>

      {/* Extract Audio */}
      <div className="space-y-1 border border-gray-700 rounded p-2">
        <p className="text-xs font-medium text-gray-300">Extract Audio</p>
        <button onClick={() => run('extract', () => voiceDubbingApi.extract(vp))}
          disabled={!!loading || !vp}
          className="w-full py-1.5 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-medium">
          {loading === 'extract' ? 'Extracting…' : 'Extract Audio Track'}
        </button>
        {result.extract && <p className="text-green-400 text-xs truncate">✓ {result.extract}</p>}
      </div>

      {/* Mute */}
      <div className="space-y-1 border border-gray-700 rounded p-2">
        <p className="text-xs font-medium text-gray-300">Mute Video</p>
        <button onClick={() => run('mute', () => voiceDubbingApi.mute(vp))}
          disabled={!!loading || !vp}
          className="w-full py-1.5 rounded bg-gray-600 hover:bg-gray-500 disabled:opacity-50 text-xs font-medium">
          {loading === 'mute' ? 'Muting…' : 'Remove Audio'}
        </button>
        {result.mute && <p className="text-green-400 text-xs truncate">✓ {result.mute}</p>}
      </div>

      {/* Replace Audio */}
      <div className="space-y-2 border border-gray-700 rounded p-2">
        <p className="text-xs font-medium text-gray-300">Replace Audio</p>
        <div className="space-y-1">
          <label className="text-xs text-gray-400">New Audio Path</label>
          <input value={ap} onChange={e => setAp(e.target.value)} placeholder="media_storage/voiceover.wav"
            className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs" />
        </div>
        <div className="flex gap-3">
          <div className="flex-1">
            <label className="text-xs text-gray-400">Original: {keepVol.toFixed(1)}</label>
            <input type="range" min={0} max={1} step={0.05} value={keepVol} onChange={e => setKeepVol(Number(e.target.value))}
              className="w-full accent-blue-500" />
          </div>
          <div className="flex-1">
            <label className="text-xs text-gray-400">New Audio: {newVol.toFixed(1)}</label>
            <input type="range" min={0} max={5} step={0.1} value={newVol} onChange={e => setNewVol(Number(e.target.value))}
              className="w-full accent-green-500" />
          </div>
        </div>
        <button onClick={() => run('replace', () => voiceDubbingApi.replace(vp, ap, keepVol, newVol))}
          disabled={!!loading || !vp || !ap}
          className="w-full py-1.5 rounded bg-green-700 hover:bg-green-600 disabled:opacity-50 text-xs font-medium">
          {loading === 'replace' ? 'Processing…' : 'Replace Audio'}
        </button>
        {result.replace && <p className="text-green-400 text-xs truncate">✓ {result.replace}</p>}
      </div>
    </div>
  );
}
