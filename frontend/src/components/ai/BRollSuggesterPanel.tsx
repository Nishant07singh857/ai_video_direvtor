'use client';
import { useState } from 'react';
import { Film, Loader2, Search } from 'lucide-react';
import { brollApi } from '@/lib/api';

export function BRollSuggesterPanel({
  projectId,
  timelineId,
  initialText,
}: {
  projectId?: string;
  timelineId?: string;
  initialText?: string;
}) {
  const [text, setText] = useState(initialText ?? '');
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [queries, setQueries] = useState<string[]>([]);
  const [loading, setLoading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function suggest() {
    if (!text.trim()) return;
    setLoading('suggest');
    setError(null);
    try {
      const r = await brollApi.suggest(text);
      setSuggestions(r.data?.suggestions ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Failed to get suggestions');
    } finally {
      setLoading(null);
    }
  }

  async function searchQ() {
    if (!text.trim()) return;
    setLoading('query');
    setError(null);
    try {
      const r = await brollApi.searchQueries(text);
      setQueries(r.data?.queries ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Failed to get queries');
    } finally {
      setLoading(null);
    }
  }

  return (
    <div className="space-y-4 text-sm">
      <div className="director-kicker flex items-center gap-2">
        <Film size={14} />
        B-Roll Suggester
      </div>

      {error && <p className="text-[11px] text-rose-400">{error}</p>}

      <div>
        <label className="director-label">Script / Scene Description</label>
        <textarea
          value={text}
          onChange={e => { setText(e.target.value); setError(null); }}
          placeholder="Paste transcript or scene description…"
          rows={4}
          className="director-input mt-1 resize-none"
        />
      </div>

      <div className="flex gap-2">
        <button
          className="director-btn flex-1"
          onClick={() => void suggest()}
          disabled={!!loading || !text.trim()}
        >
          {loading === 'suggest' ? <Loader2 size={12} className="animate-spin" /> : <Film size={12} />}
          Suggest B-Roll
        </button>
        <button
          className="director-btn flex-1"
          onClick={() => void searchQ()}
          disabled={!!loading || !text.trim()}
        >
          {loading === 'query' ? <Loader2 size={12} className="animate-spin" /> : <Search size={12} />}
          Search Queries
        </button>
      </div>

      {suggestions.length > 0 && (
        <div className="space-y-1.5">
          <div className="text-[11px] font-medium">B-Roll Suggestions</div>
          <div className="flex flex-wrap gap-1.5">
            {suggestions.map((s, i) => (
              <span key={i} className="rounded-full bg-blue-900/40 border border-blue-700/50 px-2.5 py-0.5 text-[11px] text-blue-200">
                {s}
              </span>
            ))}
          </div>
        </div>
      )}

      {queries.length > 0 && (
        <div className="space-y-1.5">
          <div className="text-[11px] font-medium">Stock Footage Queries</div>
          <div className="space-y-1">
            {queries.map((q, i) => (
              <div key={i} className="flex items-center gap-2 rounded bg-[#10151c] px-2 py-1.5">
                <Search size={11} className="shrink-0 director-muted" />
                <span className="text-[11px] flex-1">{q}</span>
                <button
                  className="text-[10px] director-muted hover:text-white"
                  onClick={() => navigator.clipboard.writeText(q)}
                >
                  Copy
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
