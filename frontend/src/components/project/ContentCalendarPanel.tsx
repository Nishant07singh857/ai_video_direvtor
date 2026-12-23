'use client';
import { useCallback, useEffect, useState } from 'react';
import { contentCalendarApi } from '@/lib/api';

const PLATFORMS = ['youtube', 'instagram', 'tiktok', 'twitter', 'linkedin', 'facebook'];
const STATUS_COLORS: Record<string, string> = {
  draft: 'bg-gray-600', scheduled: 'bg-blue-600', published: 'bg-green-700', cancelled: 'bg-red-700',
};

export function ContentCalendarPanel({ projectId }: { projectId?: string }) {
  const [entries, setEntries] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [filter, setFilter] = useState<'all' | 'upcoming'>('all');
  const [form, setForm] = useState({ title: '', platform: 'youtube', scheduled_date: '', description: '' });

  const load = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const r = filter === 'upcoming'
        ? await contentCalendarApi.upcoming(30)
        : await contentCalendarApi.listEntries(projectId);
      setEntries(r?.entries ?? []);
    } catch (e: any) { setError(e?.response?.data?.detail ?? e.message); }
    finally { setLoading(false); }
  }, [filter, projectId]);

  useEffect(() => { void load(); }, [load]);

  async function addEntry() {
    if (!form.title || !form.scheduled_date) return;
    try {
      await contentCalendarApi.createEntry({ project_id: projectId ?? '', ...form });
      setForm({ title: '', platform: 'youtube', scheduled_date: '', description: '' });
      setShowAdd(false);
      await load();
    } catch (e: any) { setError(e.message); }
  }

  async function updateStatus(id: string, status: string) {
    try { await contentCalendarApi.updateEntry(id, { status }); await load(); }
    catch (e: any) { setError(e.message); }
  }

  async function deleteEntry(id: string) {
    if (!confirm('Delete this entry?')) return;
    try { await contentCalendarApi.deleteEntry(id); await load(); }
    catch (e: any) { setError(e.message); }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <div className="flex items-center justify-between">
        <h3 className="font-semibold text-base">Content Calendar</h3>
        <button onClick={() => setShowAdd(!showAdd)}
          className="px-2 py-1 rounded bg-blue-600 hover:bg-blue-700 text-xs">+ Add</button>
      </div>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <div className="flex gap-1">
        {(['all', 'upcoming'] as const).map(f => (
          <button key={f} onClick={() => setFilter(f)}
            className={`px-3 py-1 rounded text-xs ${filter === f ? 'bg-blue-600' : 'bg-gray-700 hover:bg-gray-600'}`}>
            {f === 'upcoming' ? 'Upcoming 30d' : 'All'}
          </button>
        ))}
      </div>

      {showAdd && (
        <div className="border border-gray-700 rounded p-3 space-y-2">
          <input value={form.title} onChange={e => setForm(p => ({ ...p, title: e.target.value }))}
            aria-label="Entry title" placeholder="Entry title…"
            className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs" />
          <div className="flex gap-2">
            <select aria-label="Platform" value={form.platform} onChange={e => setForm(p => ({ ...p, platform: e.target.value }))}
              className="flex-1 bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs">
              {PLATFORMS.map(p => <option key={p}>{p}</option>)}
            </select>
            <input aria-label="Scheduled date and time" type="datetime-local" value={form.scheduled_date}
              onChange={e => setForm(p => ({ ...p, scheduled_date: e.target.value }))}
              className="flex-1 bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs" />
          </div>
          <textarea value={form.description} onChange={e => setForm(p => ({ ...p, description: e.target.value }))}
            aria-label="Entry description" placeholder="Description…" rows={2}
            className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs" />
          <div className="flex gap-2">
            <button onClick={addEntry}
              className="flex-1 py-1 rounded bg-green-700 hover:bg-green-600 text-xs font-medium">Save</button>
            <button onClick={() => setShowAdd(false)}
              className="flex-1 py-1 rounded bg-gray-700 hover:bg-gray-600 text-xs">Cancel</button>
          </div>
        </div>
      )}

      {loading && <p className="text-gray-400 text-xs">Loading…</p>}

      {!loading && entries.length === 0 && (
        <p className="text-gray-400 text-xs text-center py-4">No calendar entries yet.</p>
      )}

      <div className="space-y-2 max-h-80 overflow-y-auto">
        {entries.map(e => (
          <div key={e.id} className="bg-gray-800 rounded p-2 space-y-1">
            <div className="flex items-center gap-2">
              <span className={`px-1.5 rounded text-xs text-white ${STATUS_COLORS[e.status] ?? 'bg-gray-600'}`}>{e.status}</span>
              <span className="font-medium text-xs flex-1 truncate">{e.title}</span>
              <button onClick={() => deleteEntry(e.id)} className="text-red-400 hover:text-red-300 text-xs">✕</button>
            </div>
            <div className="flex items-center gap-3 text-xs text-gray-400">
              <span>📅 {e.scheduled_date?.slice(0, 10)}</span>
              <span>📡 {e.platform}</span>
            </div>
            <div className="flex gap-1">
              {['draft', 'scheduled', 'published', 'cancelled'].map(s => (
                <button key={s} onClick={() => updateStatus(e.id, s)}
                  disabled={e.status === s}
                  className={`px-1.5 py-0.5 rounded text-xs ${e.status === s ? `${STATUS_COLORS[s]} opacity-50` : 'bg-gray-700 hover:bg-gray-600'}`}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
