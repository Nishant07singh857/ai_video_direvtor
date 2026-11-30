'use client';

import { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, Lightbulb, Loader2, RefreshCw } from 'lucide-react';
import { errorLearningApi } from '@/lib/api';

interface ErrorEvent {
  id: string;
  event_type: string;
  error_message: string;
  message?: string;
  context_json?: Record<string, unknown>;
  resolved: boolean;
  created_at: string;
  suggested_fix?: string;
}

type FilterMode = 'all' | 'open' | 'resolved';

export function ErrorLearningPanel({ projectId }: { projectId?: string }) {
  const [events, setEvents] = useState<ErrorEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<FilterMode>('all');
  const [suggestingId, setSuggestingId] = useState<string | null>(null);
  const [resolvingId, setResolvingId] = useState<string | null>(null);
  const [error, setError] = useState('');

  async function loadEvents() {
    setLoading(true);
    setError('');
    try {
      const data = await errorLearningApi.list();
      const raw = Array.isArray(data) ? data : (data as any)?.events ?? [];
      setEvents(raw);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Failed to load error events');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void loadEvents(); }, []);

  async function handleSuggestFix(ev: ErrorEvent) {
    setSuggestingId(ev.id);
    try {
      const data = await errorLearningApi.suggestFix(ev.event_type, ev.error_message || ev.message || '');
      const suggestion: string = data?.suggestion ?? 'No suggestion available.';
      setEvents(prev => prev.map(e => e.id === ev.id ? { ...e, suggested_fix: suggestion } : e));
    } catch {
      setEvents(prev => prev.map(e => e.id === ev.id ? { ...e, suggested_fix: 'Could not generate suggestion.' } : e));
    } finally {
      setSuggestingId(null);
    }
  }

  async function handleResolve(id: string) {
    setResolvingId(id);
    try {
      await errorLearningApi.resolve(id);
      setEvents(prev => prev.map(e => e.id === id ? { ...e, resolved: true } : e));
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'Failed to resolve error');
    } finally {
      setResolvingId(null);
    }
  }

  const filtered = events.filter(e => {
    if (filter === 'open') return !e.resolved;
    if (filter === 'resolved') return Boolean(e.resolved);
    return true;
  });
  const totalCount = events.length;
  const resolvedCount = events.filter(e => e.resolved).length;
  const autoFixRate = totalCount > 0 ? Math.round((resolvedCount / totalCount) * 100) : 0;

  return (
    <div className="space-y-4 text-sm">
      <div className="director-kicker">Error Learning</div>

      <div className="grid grid-cols-3 gap-2">
        {[
          ['Total', totalCount],
          ['Resolved', resolvedCount],
          ['Fix Rate', `${autoFixRate}%`],
        ].map(([label, val]) => (
          <div key={label as string} className="rounded-md bg-[#10151c] p-2 text-center">
            <div className="text-[10px] director-muted">{label}</div>
            <strong className="mt-1 block text-sm">{val}</strong>
          </div>
        ))}
      </div>

      <div className="flex items-center justify-between gap-2">
        <div className="director-tabs w-auto">
          {(['all', 'open', 'resolved'] as FilterMode[]).map(f => (
            <button key={f} aria-pressed={filter === f} onClick={() => setFilter(f)} className="capitalize">
              {f}
            </button>
          ))}
        </div>
        <button className="director-btn icon" onClick={() => void loadEvents()} disabled={loading} title="Refresh">
          {loading ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
        </button>
      </div>

      {error && <p className="text-[11px] text-rose-400">{error}</p>}

      {loading ? (
        <div className="director-empty"><Loader2 size={24} className="animate-spin" /><span>Loading events…</span></div>
      ) : filtered.length === 0 ? (
        <div className="director-empty"><CheckCircle2 size={24} className="text-emerald-400" /><span>No {filter === 'all' ? '' : filter} errors — all clear!</span></div>
      ) : (
        <div className="space-y-3">
          {filtered.map(ev => (
            <div key={ev.id} className="rounded-md border border-[#29313b] bg-[#0f1419] p-3 space-y-2">
              <div className="flex items-start gap-2">
                {ev.resolved
                  ? <CheckCircle2 size={14} className="mt-0.5 text-emerald-400 shrink-0" />
                  : <AlertTriangle size={14} className="mt-0.5 text-amber-400 shrink-0" />}
                <div className="min-w-0 flex-1">
                  <div className="font-mono text-[11px] text-amber-300">{ev.event_type}</div>
                  <div className="text-[11px] director-muted mt-0.5 break-words">{ev.error_message || ev.message}</div>
                  {ev.created_at && (
                    <div className="text-[10px] director-muted mt-1">{new Date(ev.created_at).toLocaleString()}</div>
                  )}
                </div>
                <span className={`text-[10px] rounded px-1.5 py-0.5 shrink-0 ${ev.resolved ? 'bg-emerald-900/40 text-emerald-300' : 'bg-amber-900/40 text-amber-300'}`}>
                  {ev.resolved ? 'resolved' : 'open'}
                </span>
              </div>

              {ev.suggested_fix && (
                <div className="rounded bg-[#1a2230] p-2 text-[11px] flex gap-2">
                  <Lightbulb size={13} className="shrink-0 mt-0.5 text-blue-300" />
                  <span className="director-muted">{ev.suggested_fix}</span>
                </div>
              )}

              {!ev.resolved && (
                <div className="flex gap-2 pt-1">
                  <button
                    className="director-btn text-[11px] flex-1"
                    onClick={() => void handleSuggestFix(ev)}
                    disabled={suggestingId === ev.id}
                  >
                    {suggestingId === ev.id ? <Loader2 size={12} className="animate-spin" /> : <Lightbulb size={12} />}
                    Suggest Fix
                  </button>
                  <button
                    className="director-btn primary text-[11px] flex-1"
                    onClick={() => void handleResolve(ev.id)}
                    disabled={resolvingId === ev.id}
                  >
                    {resolvingId === ev.id ? <Loader2 size={12} className="animate-spin" /> : <CheckCircle2 size={12} />}
                    Resolve
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
