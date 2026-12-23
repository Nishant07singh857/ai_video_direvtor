'use client';
import { useState } from 'react';
import { chaptersApi } from '@/lib/api';

interface Chapter {
  title: string;
  time?: number;
  start_time?: number;
  time_str?: string;
}

function fmtTime(s: number) {
  const safe = Number.isFinite(s) ? Math.max(0, s) : 0;
  const m = Math.floor(safe / 60);
  const sec = Math.floor(safe % 60);
  return `${m}:${sec.toString().padStart(2, '0')}`;
}

export function ChaptersPanel({
  mediaId,
  filePath,
  segments,
}: {
  mediaId?: string;
  filePath?: string;
  segments?: any[];
}) {
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [description, setDescription] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  async function fromTranscript() {
    if (!segments?.length) {
      setError('No transcript or timeline segments available');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const normalized = segments.map((s: any, idx: number) => {
        const start = Number(s.start_time ?? s.start ?? s.timeline_start ?? idx * 5);
        const dur = Number(s.timeline_duration ?? s.duration ?? 5);
        const end = Number(s.end_time ?? s.end ?? s.timeline_end ?? start + dur);
        return {
          start_time: start,
          end_time: end,
          text: String(s.text ?? s.label ?? s.title ?? `Segment ${idx + 1}`),
        };
      });
      const r = await chaptersApi.fromTranscript(normalized);
      setChapters(r?.chapters ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e.message);
    } finally {
      setLoading(false);
    }
  }

  async function fromScenes() {
    if (!mediaId && !filePath) {
      setError('Select a media asset first');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const r = await chaptersApi.fromScenes({
        media_id: mediaId || undefined,
        file_path: !mediaId ? filePath : undefined,
      });
      setChapters(r?.chapters ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e.message);
    } finally {
      setLoading(false);
    }
  }

  async function copyDescription() {
    if (!chapters.length) return;
    setLoading(true);
    try {
      const formatted = chapters.map(ch => {
        const t = Number(ch.time ?? ch.start_time ?? 0);
        return {
          time: t,
          time_str: ch.time_str ?? fmtTime(t),
          title: ch.title,
        };
      });
      const r = await chaptersApi.formatDescription(formatted);
      setDescription(r?.description ?? '');
      await navigator.clipboard.writeText(r?.description ?? '');
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Auto-Chapters</h3>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <div className="flex gap-2">
        <button
          onClick={fromTranscript}
          disabled={loading}
          className="flex-1 py-1.5 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-medium"
        >
          From Segments
        </button>
        <button
          onClick={fromScenes}
          disabled={loading || (!mediaId && !filePath)}
          className="flex-1 py-1.5 rounded bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-xs font-medium"
        >
          From Scenes
        </button>
      </div>

      {loading && <p className="text-gray-400 text-xs">Generating chapters…</p>}

      {chapters.length > 0 && (
        <div className="space-y-2">
          {chapters.map((ch, i) => (
            <div key={i} className="flex items-center gap-2 bg-gray-800 rounded px-2 py-1.5">
              <span className="text-blue-400 font-mono text-xs w-12 shrink-0">
                {ch.time_str ?? fmtTime(Number(ch.time ?? ch.start_time ?? 0))}
              </span>
              <input
                aria-label={`Chapter ${i + 1} title`} value={ch.title}
                onChange={e => {
                  const c = [...chapters];
                  c[i] = { ...c[i], title: e.target.value };
                  setChapters(c);
                }}
                className="flex-1 bg-transparent text-xs outline-none border-b border-transparent hover:border-gray-600 focus:border-blue-500"
              />
            </div>
          ))}
          <button
            onClick={copyDescription}
            disabled={loading}
            className="w-full py-1.5 rounded bg-green-700 hover:bg-green-600 disabled:opacity-50 text-xs font-medium"
          >
            {copied ? '✓ Copied!' : 'Copy YouTube Description'}
          </button>
          {description && (
            <pre className="bg-gray-900 rounded p-2 text-xs text-gray-300 whitespace-pre-wrap">{description}</pre>
          )}
        </div>
      )}

      {chapters.length === 0 && !loading && (
        <p className="text-gray-400 text-xs text-center py-4">No chapters yet. Generate from timeline/transcript or scenes.</p>
      )}
    </div>
  );
}
