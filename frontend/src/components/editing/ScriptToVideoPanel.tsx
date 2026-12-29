'use client';
import { useState } from 'react';
import { errorMessage, scriptToVideoApi } from '@/lib/api';

function fmtDur(d: number) { return d < 60 ? `${d.toFixed(1)}s` : `${(d / 60).toFixed(1)}m`; }

const SHOT_COLORS: Record<string, string> = {
  wide: 'bg-blue-700', medium: 'bg-purple-700', close: 'bg-green-700',
  extreme_close: 'bg-red-700', aerial: 'bg-sky-700', pov: 'bg-orange-700',
  tracking: 'bg-yellow-700', pan: 'bg-pink-700',
};

export function ScriptToVideoPanel({ projectId }: { projectId?: string } = {}) {
  const [script, setScript] = useState('');
  const [fps, setFps] = useState(30);
  const [segments, setSegments] = useState<any[]>([]);
  const [broll, setBroll] = useState<any[]>([]);
  const [totalDuration, setTotalDuration] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function parseScript() {
    if (!script.trim()) return;
    setLoading(true); setError(null);
    try {
      const r = await scriptToVideoApi.parse(script, fps);
      setSegments(r.segments ?? []);
      setTotalDuration(r.timeline?.total_duration ?? 0);
      setBroll([]);
    } catch (e: any) { setError(errorMessage(e, 'Script parse fail hua')); }
    finally { setLoading(false); }
  }

  async function suggestBroll() {
    if (!script.trim()) return;
    setLoading(true); setError(null);
    try {
      const r = await scriptToVideoApi.suggestBroll(script);
      setBroll(r.suggestions ?? []);
    } catch (e: any) { setError(errorMessage(e, 'Script parse fail hua')); }
    finally { setLoading(false); }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Script → Video</h3>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <textarea value={script} onChange={e => setScript(e.target.value)}
        aria-label="Script" placeholder="Paste your script here…&#10;&#10;1. Opening wide shot of the city skyline&#10;2. Close up on the protagonist's face&#10;3. INT. Coffee shop - medium shot"
        rows={6}
        className="w-full bg-gray-800 border border-gray-600 rounded px-3 py-2 text-xs resize-y font-mono" />

      <div className="flex items-center gap-2">
        <label className="text-xs text-gray-400 shrink-0">FPS:</label>
        <select aria-label="FPS" value={fps} onChange={e => setFps(Number(e.target.value))}
          className="bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs">
          {[24, 25, 30, 60].map(f => <option key={f}>{f}</option>)}
        </select>
        <button onClick={parseScript} disabled={loading || !script.trim()}
          className="flex-1 py-1.5 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-medium">
          {loading ? 'Parsing…' : 'Parse Script'}
        </button>
        <button onClick={suggestBroll} disabled={loading || !script.trim()}
          className="flex-1 py-1.5 rounded bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-xs font-medium">
          B-Roll
        </button>
      </div>

      {segments.length > 0 && (
        <p className="rounded bg-neutral-800 p-2 text-[11px] text-neutral-300">
          Ye sirf script ka shot plan hai — timeline/video banane ke liye
          Video Banao tab me photo/video daal kar yehi script instruction
          me likho{projectId ? '' : ' (project select karo pehle)'}.
        </p>
      )}
      {segments.length > 0 && (
        <div className="space-y-2">
          <div className="flex justify-between text-xs text-gray-400">
            <span>{segments.length} segments</span>
            <span>Total: {fmtDur(totalDuration)}</span>
          </div>
          {/* Timeline bar */}
          <div className="flex h-4 rounded overflow-hidden gap-px">
            {segments.map((s, i) => (
              <div key={i} title={s.description}
                style={{ flex: s.estimated_duration }}
                className={`${SHOT_COLORS[s.shot_type] ?? 'bg-gray-600'} hover:brightness-125 cursor-pointer`} />
            ))}
          </div>
          <div className="max-h-48 overflow-y-auto space-y-1">
            {segments.map((s, i) => (
              <div key={i} className="bg-gray-800 rounded p-2 text-xs space-y-0.5">
                <div className="flex items-center gap-2">
                  <span className="text-gray-400">#{i + 1}</span>
                  <span className={`px-1.5 rounded text-white text-xs ${SHOT_COLORS[s.shot_type] ?? 'bg-gray-600'}`}>{s.shot_type}</span>
                  <span className="text-gray-400 ml-auto">{fmtDur(s.estimated_duration)}</span>
                </div>
                <p className="text-gray-300 line-clamp-2">{s.description}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {broll.length > 0 && (
        <div className="space-y-1 border-t border-gray-700 pt-3">
          <p className="text-xs font-medium text-gray-300">B-Roll Keywords</p>
          {broll.map((b, i) => (
            <div key={i} className="flex gap-2 text-xs bg-gray-800 rounded p-1.5">
              <span className="text-gray-400 shrink-0">Seg {b.segment_index + 1}:</span>
              <span className="text-blue-300">{(b.suggested_keywords ?? []).join(', ')}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
