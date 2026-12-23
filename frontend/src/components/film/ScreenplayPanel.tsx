import React, { useState, useEffect, useCallback } from 'react';
import { screenplayApi } from '@/lib/api';

export interface DialogueLine {
  id: string;
  character: string;
  text: string;
  linkedTakeId?: string;
}

export interface Scene {
  id: string;
  heading: string;
  dialogue: DialogueLine[];
  takes?: any[];
}

interface ScreenplayPanelProps {
  projectId?: string;
  selectedMediaId?: string;
  scenes?: Scene[];
  onLinkTake?: (dialogueOrSceneId: string) => void;
}

export const ScreenplayPanel: React.FC<ScreenplayPanelProps> = ({
  projectId,
  selectedMediaId,
  scenes: propScenes,
  onLinkTake,
}) => {
  const [screenplays, setScreenplays] = useState<any[]>([]);
  const [activeSp, setActiveSp] = useState<any | null>(null);
  const [scriptInput, setScriptInput] = useState('');
  const [shotlist, setShotlist] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState('');

  const loadScreenplays = useCallback(async () => {
    if (!projectId) return;
    try {
      const list = await screenplayApi.listByProject(projectId);
      setScreenplays(list || []);
      if (Array.isArray(list) && list.length > 0) {
        const full = await screenplayApi.get(list[0].id);
        setActiveSp(full);
      }
    } catch {
      setScreenplays([]);
    }
  }, [projectId]);

  useEffect(() => {
    void loadScreenplays();
  }, [loadScreenplays]);

  const handleImportParse = async () => {
    if (!projectId || !scriptInput.trim()) return;
    setBusy(true);
    setStatusMsg('');
    try {
      const created = await screenplayApi.parseImport(projectId, scriptInput);
      const full = await screenplayApi.get(created.id);
      setActiveSp(full);
      setScriptInput('');
      setStatusMsg(`Parsed ${created.scenes_count} scenes, ${created.dialogue_count} lines.`);
      await loadScreenplays();
    } catch (err: any) {
      setStatusMsg(err?.response?.data?.detail || 'Script parse failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleLinkTake = async (sceneId: string) => {
    if (onLinkTake) {
      onLinkTake(sceneId);
      return;
    }
    if (!selectedMediaId || !activeSp) {
      setStatusMsg('Select a media asset in the bin first to link a take.');
      return;
    }
    setBusy(true);
    try {
      await screenplayApi.linkTake(sceneId, selectedMediaId);
      const full = await screenplayApi.get(activeSp.id);
      setActiveSp(full);
      setStatusMsg('Linked active media as Circle Take.');
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateShotlist = async () => {
    if (!activeSp?.id) return;
    setBusy(true);
    try {
      const res = await screenplayApi.generateShotlist(activeSp.id);
      setShotlist(res?.shotlist || []);
    } finally {
      setBusy(false);
    }
  };

  const displayScenes: Scene[] = propScenes || activeSp?.scenes || [];

  return (
    <div className="flex flex-col h-full bg-neutral-900 border border-neutral-800 rounded text-neutral-200 overflow-hidden">
      <div className="p-2.5 border-b border-neutral-800 bg-neutral-950 flex items-center justify-between">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
          Screenplay {activeSp?.title ? `· ${activeSp.title}` : ''}
        </h2>
        {activeSp?.id && (
          <button
            onClick={() => void handleGenerateShotlist()}
            disabled={busy}
            className="text-[11px] bg-blue-600 hover:bg-blue-500 px-2 py-0.5 rounded text-white"
          >
            Shot List
          </button>
        )}
      </div>

      {projectId && (
        <div className="p-2.5 border-b border-neutral-800 space-y-2">
          <textarea
            rows={3}
            value={scriptInput}
            onChange={(e) => setScriptInput(e.target.value)}
            aria-label="Screenplay text" placeholder={'INT. STUDIO - DAY\nHOST\nWelcome back to the channel.'}
            className="w-full bg-neutral-800 text-xs rounded p-2 outline-none border border-neutral-700"
          />
          <button
            onClick={() => void handleImportParse()}
            disabled={busy || !scriptInput.trim()}
            className="w-full bg-neutral-700 hover:bg-neutral-600 disabled:opacity-50 text-xs py-1.5 rounded font-medium"
          >
            {busy ? 'Parsing…' : 'Parse & Import Fountain Script'}
          </button>
          {statusMsg && <p className="text-[11px] text-emerald-400">{statusMsg}</p>}
        </div>
      )}

      <div className="flex-1 overflow-y-auto p-3 space-y-4">
        {displayScenes.map((scene) => (
          <div key={scene.id} className="space-y-2 border border-neutral-800 rounded p-2">
            <div className="flex items-center justify-between bg-neutral-800 p-1.5 rounded">
              <h3 className="text-xs font-bold text-neutral-100 uppercase truncate">{scene.heading}</h3>
              <button
                onClick={() => void handleLinkTake(scene.id)}
                className="text-[10px] bg-neutral-700 hover:bg-neutral-600 px-2 py-0.5 rounded flex-shrink-0"
              >
                + Link Take ({scene.takes?.length || 0})
              </button>
            </div>
            <div className="space-y-2 pl-2">
              {(scene.dialogue || []).map((line) => (
                <div key={line.id} className="text-xs">
                  <div className="font-semibold text-neutral-400 uppercase">{line.character}</div>
                  <p className="text-neutral-200">&ldquo;{line.text}&rdquo;</p>
                </div>
              ))}
            </div>
          </div>
        ))}

        {shotlist.length > 0 && (
          <div className="border-t border-neutral-800 pt-2 space-y-1">
            <div className="text-xs font-semibold text-blue-400">Generated Shot List ({shotlist.length})</div>
            {shotlist.map((sh, i) => (
              <div key={i} className="text-[11px] bg-neutral-800/60 p-1.5 rounded">
                <span className="uppercase font-semibold text-neutral-300">[{sh.shot_type}]</span>{' '}
                {sh.description} ({sh.duration_seconds}s)
              </div>
            ))}
          </div>
        )}

        {displayScenes.length === 0 && screenplays.length === 0 && (
          <div className="text-xs text-neutral-400 text-center mt-6">
            No screenplay loaded. Paste Fountain script above to parse scenes &amp; dialogue.
          </div>
        )}
      </div>
    </div>
  );
};
