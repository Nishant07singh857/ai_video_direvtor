'use client';
import { useState } from 'react';
import { chaptersApi } from '@/lib/api';

interface Chapter { title: string; start_time: number; end_time?: number; }

function fmtTime(s: number) {
  const m = Math.floor(s / 60), sec = Math.floor(s % 60);
  return `${m}:${sec.toString().padStart(2, '0')}`;
}

export function ChaptersPanel({ filePath, segments }: { filePath?: string; segments?: any[] }) {
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [description, setDescription] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  async function fromTranscript() {
    if (!segments?.length) { setError('No transcript segments available'); return; }
    setLoading(true); setError(null);
    try {
      const r = await chaptersApi.fromTranscript(segments);
      setChapters(r.chapters ?? []);
    } catch (e: any) { setError(e.message); }
    finally { setLoading(false); }
  }

  async function fromScenes() {
    if (!filePath) { setError('No file path available'); return; }
    setLoading(true); setError(null);
    try {
      const r = await chaptersApi.fromScenes(filePath);
      setChapters(r.chapters ?? []);
    } catch (e: any) { setError(e.message); }
    finally { setLoading(false); }
  }

  async function copyDescription() {
    if (!chapters.length) return;
    setLoading(true);
    try {
      const r = await chaptersApi.formatDescription(chapters);
      setDescription(r.description);
      await navigator.clipboard.writeText(r.description);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (e: any) { setError(e.message); }
    finally { setLoading(false); }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Auto-Chapters</h3>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <div className="flex gap-2">
        <button onClick={fromTranscript} disabled={loading}
          className="flex-1 py-1.5 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-medium">
          From Transcript
        </button>
        <button onClick={fromScenes} disabled={loading}
          className="flex-1 py-1.5 rounded bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-xs font-medium">
          From Scenes
        </button>
      </div>

      {loading && <p className="text-gray-400 text-xs">Generating chapters…</p>}

      {chapters.length > 0 && (
        <div className="space-y-2">
          {chapters.map((ch, i) => (
            <div key={i} className="flex items-center gap-2 bg-gray-800 rounded px-2 py-1.5">
              <span className="text-blue-400 font-mono text-xs w-12 shrink-0">{fmtTime(ch.start_time)}</span>
              <input value={ch.title} onChange={e => {
                const c = [...chapters]; c[i] = { ...c[i], title: e.target.value }; setChapters(c);
              }} className="flex-1 bg-transparent text-xs outline-none border-b border-transparent hover:border-gray-600 focus:border-blue-500" />
            </div>
          ))}
          <button onClick={copyDescription} disabled={loading}
            className="w-full py-1.5 rounded bg-green-700 hover:bg-green-600 disabled:opacity-50 text-xs font-medium">
            {copied ? '✓ Copied!' : 'Copy YouTube Description'}
          </button>
        </div>
      )}

      {chapters.length === 0 && !loading && (
        <p className="text-gray-500 text-xs text-center py-4">No chapters yet. Generate from transcript or scenes.</p>
      )}
    </div>
  );
}
