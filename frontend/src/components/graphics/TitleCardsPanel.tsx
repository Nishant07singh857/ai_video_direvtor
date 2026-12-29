'use client';
import { useEffect, useState } from 'react';
import { errorMessage, titleCardsApi } from '@/lib/api';
import { UtilityDownload } from '@/components/UtilityDownload';

const STYLE_DESCRIPTIONS: Record<string, string> = {
  minimal: 'Clean white on black',
  cinematic: 'White on dark overlay, border shadow',
  bold: 'Yellow text, strong border',
  lower_third: 'Bottom overlay bar',
  end_screen: 'Full screen title card',
  subtitle_banner: 'Semi-transparent banner',
};

export function TitleCardsPanel({ projectId, timelineId }: { projectId?: string; timelineId?: string } = {}) {
  const [styles, setStyles] = useState<string[]>([]);
  const [text, setText] = useState('My Title');
  const [style, setStyle] = useState('minimal');
  const [duration, setDuration] = useState(5);
  const [filter, setFilter] = useState<string | null>(null);
  const [downloadUrl, setDownloadUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    titleCardsApi.listStyles()
      .then(r => setStyles((r.styles ?? []).map((s: any) => s.name ?? s)))
      .catch((e) => {
        setStyles(Object.keys(STYLE_DESCRIPTIONS));
        setError(errorMessage(e, 'Styles load nahi hue — built-in list dikha rahe hain'));
      });
  }, []);

  async function generate() {
    if (!text.trim()) return;
    setLoading(true); setError(null);
    try {
      const r = await titleCardsApi.generate(text, style, 1920, 1080, duration);
      setDownloadUrl(r.download_url ?? null);
    } catch (e: any) { setError(errorMessage(e, 'Title card fail hua')); }
    finally { setLoading(false); }
  }

  async function getFilter() {
    if (!text.trim()) return;
    setLoading(true); setError(null);
    try {
      const r = await titleCardsApi.getDrawtextFilter(text, style, undefined, undefined, 0, duration);
      setFilter(r.filter);
    } catch (e: any) { setError(errorMessage(e, 'Title card fail hua')); }
    finally { setLoading(false); }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Title Cards</h3>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <div className="space-y-2">
        <label className="text-xs text-gray-400">Text</label>
        <input aria-label="Text" value={text} onChange={e => setText(e.target.value)} placeholder="Enter title text…"
          className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1.5 text-sm" />
      </div>

      <div className="space-y-2">
        <label className="text-xs text-gray-400">Style</label>
        <select aria-label="Style" value={style} onChange={e => setStyle(e.target.value)}
          className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1.5 text-xs">
          {(styles.length ? styles : Object.keys(STYLE_DESCRIPTIONS)).map(s => (
            <option key={s} value={s}>{s} — {STYLE_DESCRIPTIONS[s] ?? ''}</option>
          ))}
        </select>
      </div>

      <div className="space-y-1">
        <label className="text-xs text-gray-400">Duration: {duration}s</label>
        <input aria-label="Duration" type="range" min={1} max={30} value={duration} onChange={e => setDuration(Number(e.target.value))}
          className="w-full accent-blue-500" />
      </div>

      <div className="flex gap-2">
        <button onClick={generate} disabled={loading || !text.trim()}
          className="flex-1 py-1.5 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-medium">
          {loading ? 'Generating…' : 'Generate Video'}
        </button>
        <button onClick={getFilter} disabled={loading || !text.trim()}
          className="flex-1 py-1.5 rounded bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-xs font-medium">
          Get FFmpeg Filter
        </button>
      </div>

      {downloadUrl && <UtilityDownload downloadUrl={downloadUrl} label="Title video download karo" />}
      <p className="text-[11px] text-gray-400">
        Title video download karke media bin me upload karo, ya Graphics
        tab se seedha timeline par title lagao.
        {projectId && timelineId ? '' : ' (Timeline select nahi hai.)'}
      </p>
      {filter && <pre className="bg-gray-900 rounded p-2 text-xs text-green-400 whitespace-pre-wrap break-all">{filter}</pre>}
    </div>
  );
}
