'use client';
import { useEffect, useState } from 'react';
import { Brain, Loader2, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { aiMemoryApi } from '@/lib/api';

interface Preference {
  id?: string;
  key?: string;
  preference_key?: string;
  value?: unknown;
  preference_value?: unknown;
}

interface EditPattern {
  id?: string;
  edit_type?: string;
  created_at?: string;
}

export function AIMemoryPanel({ projectId }: { projectId?: string }) {
  const [prefs, setPrefs] = useState<Preference[]>([]);
  const [context, setContext] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [newPrefKey, setNewPrefKey] = useState('');
  const [newPrefVal, setNewPrefVal] = useState('');
  const [saving, setSaving] = useState(false);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const [prefsRes, ctxRes] = await Promise.all([
        aiMemoryApi.getPreferences(),
        aiMemoryApi.getContext(),
      ]);
      const rawPrefs = prefsRes.data;
      setPrefs(Array.isArray(rawPrefs) ? rawPrefs : rawPrefs?.preferences ?? []);
      setContext(ctxRes.data ?? null);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Failed to load memory');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void load(); }, []);

  async function addPref() {
    if (!newPrefKey.trim() || !newPrefVal.trim()) return;
    setSaving(true);
    try {
      await aiMemoryApi.savePreference(newPrefKey.trim(), newPrefVal.trim());
      setNewPrefKey('');
      setNewPrefVal('');
      await load();
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Save failed');
    } finally {
      setSaving(false);
    }
  }

  async function recordPattern(editType: string) {
    try {
      await aiMemoryApi.recordPattern({
        edit_type: editType,
        before_json: {},
        after_json: {},
        project_id: projectId,
      });
    } catch {
      /* non-critical */
    }
  }

  const prefKey = (p: Preference) => p.key ?? p.preference_key ?? '?';
  const prefVal = (p: Preference) => String(p.value ?? p.preference_value ?? '');

  return (
    <div className="space-y-4 text-sm">
      <div className="director-kicker flex items-center gap-2">
        <Brain size={14} />
        AI Memory
      </div>
      <p className="text-[11px] director-muted">Stored preferences shape AI suggestions across your projects.</p>

      {error && <p className="text-[11px] text-rose-400">{error}</p>}

      {/* Context summary */}
      {context && Object.keys(context).length > 0 && (
        <div className="rounded bg-[#10151c] p-2.5 space-y-1">
          <div className="text-[10px] director-muted font-semibold">AI Context</div>
          {Object.entries(context).map(([k, v]) => (
            <div key={k} className="flex gap-2 text-[11px]">
              <span className="director-muted w-28 shrink-0 truncate">{k}</span>
              <span className="truncate">{String(v)}</span>
            </div>
          ))}
        </div>
      )}

      {/* Preferences */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium">Preferences</span>
          <button className="director-btn icon" onClick={() => void load()} disabled={loading} title="Refresh">
            {loading ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
          </button>
        </div>

        {prefs.length === 0 && !loading && (
          <p className="text-[11px] director-muted">No preferences saved yet.</p>
        )}

        {prefs.map((pref, i) => (
          <div key={pref.id ?? i} className="flex items-center gap-2 rounded bg-[#10151c] px-2 py-1.5">
            <span className="director-muted text-[11px] w-24 shrink-0 truncate">{prefKey(pref)}</span>
            <span className="text-[11px] flex-1 truncate">{prefVal(pref)}</span>
          </div>
        ))}

        {/* Add new preference */}
        <div className="flex gap-1 pt-1">
          <input
            value={newPrefKey}
            onChange={e => setNewPrefKey(e.target.value)}
            aria-label="Preference key" placeholder="Key (e.g. pace)"
            className="director-input flex-1 text-[11px]"
          />
          <input
            value={newPrefVal}
            onChange={e => setNewPrefVal(e.target.value)}
            aria-label="Preference value" placeholder="Value"
            className="director-input flex-1 text-[11px]"
            onKeyDown={e => e.key === 'Enter' && void addPref()}
          />
          <button
            className="director-btn icon"
            onClick={() => void addPref()}
            disabled={saving || !newPrefKey.trim() || !newPrefVal.trim()}
            title="Save preference"
          >
            {saving ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />}
          </button>
        </div>
      </div>

      {/* Quick pattern recording */}
      <div className="border-t border-[#29313b] pt-3">
        <div className="text-[11px] font-medium mb-2">Record Edit Pattern</div>
        <div className="flex flex-wrap gap-1.5">
          {['cut', 'transition', 'color-grade', 'title', 'effect'].map(type => (
            <button
              key={type}
              className="director-btn text-[11px] capitalize"
              onClick={() => void recordPattern(type)}
            >
              {type}
            </button>
          ))}
        </div>
        <p className="mt-2 text-[10px] director-muted">Patterns improve future AI recommendations.</p>
      </div>
    </div>
  );
}
