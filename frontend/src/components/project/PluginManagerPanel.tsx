'use client';
import { useEffect, useState } from 'react';
import { pluginsApi } from '@/lib/api';

export function PluginManagerPanel() {
  const [data, setData] = useState<{ plugins: any[]; available: string[] }>({ plugins: [], available: [] });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    setLoading(true); setError(null);
    try { setData(await pluginsApi.list()); }
    catch (e: any) { setError(e.message); }
    finally { setLoading(false); }
  }

  useEffect(() => { load(); }, []);

  async function act(fn: () => Promise<unknown>) {
    try { await fn(); await load(); }
    catch (e: any) { setError(e.message); }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <div className="flex items-center justify-between">
        <h3 className="font-semibold text-base">Plugin Manager</h3>
        <button onClick={load} className="text-xs text-gray-400 hover:text-white">↻ Refresh</button>
      </div>
      {error && <p className="text-red-400 text-xs">{error}</p>}
      {loading && <p className="text-gray-400 text-xs">Loading…</p>}

      {/* Loaded plugins */}
      {data.plugins.length > 0 && (
        <div className="space-y-2">
          <p className="text-xs font-medium text-gray-300">Loaded ({data.plugins.length})</p>
          {data.plugins.map((p: any) => (
            <div key={p.name} className="bg-gray-800 rounded p-2 space-y-1">
              <div className="flex items-center gap-2">
                <span className={`w-2 h-2 rounded-full ${p.enabled ? 'bg-green-400' : 'bg-gray-500'}`} />
                <span className="font-medium text-xs">{p.name}</span>
                <span className="text-gray-500 text-xs">v{p.version}</span>
                <span className="ml-auto flex gap-1">
                  <button onClick={() => act(() => p.enabled ? pluginsApi.disable(p.name) : pluginsApi.enable(p.name))}
                    className={`px-2 py-0.5 rounded text-xs ${p.enabled ? 'bg-yellow-700 hover:bg-yellow-600' : 'bg-green-700 hover:bg-green-600'}`}>
                    {p.enabled ? 'Disable' : 'Enable'}
                  </button>
                  <button onClick={() => act(() => pluginsApi.unload(p.name))}
                    className="px-2 py-0.5 rounded bg-red-700 hover:bg-red-600 text-xs">Unload</button>
                </span>
              </div>
              {p.description && <p className="text-gray-400 text-xs">{p.description}</p>}
              {p.hooks?.length > 0 && (
                <p className="text-xs text-blue-400">Hooks: {p.hooks.join(', ')}</p>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Available to load */}
      {data.available.length > 0 && (
        <div className="space-y-1 border-t border-gray-700 pt-3">
          <p className="text-xs font-medium text-gray-300">Available</p>
          {data.available
            .filter(a => !data.plugins.some((p: any) => p.name === a))
            .map(name => (
              <div key={name} className="flex items-center justify-between bg-gray-800 rounded px-2 py-1.5">
                <span className="text-xs">{name}</span>
                <button onClick={() => act(() => pluginsApi.load(name))}
                  className="px-2 py-0.5 rounded bg-blue-600 hover:bg-blue-700 text-xs">Load</button>
              </div>
            ))}
        </div>
      )}

      {data.plugins.length === 0 && data.available.length === 0 && !loading && (
        <p className="text-gray-500 text-xs text-center py-4">No plugins found. Place .py files in the plugins/ directory.</p>
      )}
    </div>
  );
}
