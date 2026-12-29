'use client';

import React, { useState, useEffect, useCallback } from 'react';
import { Volume2, VolumeX, AlertCircle, Loader2 } from 'lucide-react';
import { aiDirectorApi } from '@/lib/api';

interface MixerTrack {
  id: string;
  label: string;
  volume: number; // linear multiplier 0.0 - 2.0 (1.0 = 0.0 dB)
  pan: number; // -1.0 .. 1.0
  muted: boolean;
  solo: boolean;
  clipCount: number;
}

interface AudioMixerProps {
  projectId: string;
  activeTimelineId?: string;
  timelineJson?: Record<string, any> | null;
  onTimelinePatch?: (nextJson: any) => Promise<void>;
}

const linearToDbLabel = (gain: number): string => {
  if (gain <= 0.001) return '-inf dB';
  const db = 20 * Math.log10(gain);
  return `${db >= 0 ? '+' : ''}${db.toFixed(1)} dB`;
};

const normalizeVolume = (raw: unknown): number => {
  const num = Number(raw);
  if (!Number.isFinite(num) || num < 0) return 1.0;
  // Support legacy 0..100 stored scales honestly by converting percentage only if > 2.0
  const linear = num > 2.0 ? num / 100.0 : num;
  return Math.max(0.0, Math.min(2.0, linear));
};

export const AudioMixer: React.FC<AudioMixerProps> = ({ projectId, activeTimelineId, timelineJson, onTimelinePatch }) => {
  const [tracks, setTracks] = useState<MixerTrack[]>([]);
  const [rawTimelineJson, setRawTimelineJson] = useState<Record<string, any> | null>(null);
  const [masterVolume, setMasterVolume] = useState<number>(1.0);
  const [masterMuted, setMasterMuted] = useState<boolean>(false);
  const [loading, setLoading] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const loadTimelineAudio = useCallback(async () => {
    if (!projectId || !activeTimelineId) {
      setTracks([]);
      setRawTimelineJson(null);
      return;
    }

    setLoading(true);
    setError(null);
    try {
      // Read-only hydrate; never PATCH defaults automatically. Prefer the
      // parent's canonical timelineJson so we never work from a stale copy.
      const tJson = timelineJson
        ?? (await aiDirectorApi.getTimeline(projectId, activeTimelineId)).data?.timeline_json
        ?? {};
      setRawTimelineJson(tJson);

      const audioSettings = tJson.audio_settings || {};
      setMasterVolume(normalizeVolume(audioSettings.master_volume ?? 1.0));
      setMasterMuted(Boolean(audioSettings.master_muted ?? false));

      const jsonTracks: any[] = Array.isArray(tJson.tracks) ? tJson.tracks : [];
      const mapped: MixerTrack[] = jsonTracks
        .filter((t) => t.type === 'audio' || (Array.isArray(t.clips) && t.clips.some((c: any) => c.type === 'audio')))
        .map((t, idx) => ({
          id: String(t.id || `audio-${idx}`),
          label: String(t.name || t.id || `Audio Track ${idx + 1}`),
          volume: normalizeVolume(t.volume ?? 1.0),
          pan: Math.max(-1, Math.min(1, Number(t.pan ?? 0) || 0)),
          muted: Boolean(t.muted),
          solo: Boolean(t.solo),
          clipCount: Array.isArray(t.clips) ? t.clips.length : 0,
        }));

      setTracks(mapped);
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Failed to load timeline audio tracks');
    } finally {
      setLoading(false);
    }
  }, [projectId, activeTimelineId, timelineJson]);

  useEffect(() => {
    void loadTimelineAudio();
  }, [loadTimelineAudio]);

  const persistAudioState = useCallback(
    async (nextTracks: MixerTrack[], nextMasterVol: number, nextMasterMute: boolean) => {
      if (!projectId || !activeTimelineId || !rawTimelineJson) return;
      setSaving(true);
      setError(null);
      try {
        const trackMap = new Map(nextTracks.map((t) => [t.id, t]));
        const updatedJsonTracks = (Array.isArray(rawTimelineJson.tracks) ? rawTimelineJson.tracks : []).map(
          (t: any) => {
            const m = trackMap.get(String(t.id));
            if (!m) return t;
            return {
              ...t,
              volume: m.volume,
              pan: m.pan,
              muted: m.muted,
              solo: m.solo,
            };
          }
        );

        const nextAudioSettings = {
          ...(rawTimelineJson.audio_settings || {}),
          master_volume: nextMasterVol,
          master_muted: nextMasterMute,
        };

        const nextJson = {
          ...rawTimelineJson,
          tracks: updatedJsonTracks,
          audio_settings: nextAudioSettings,
        };
        if (onTimelinePatch) {
          // Canonical path: parent sends expected_version and refreshes,
          // so the editor never 409s on a version this panel bumped.
          await onTimelinePatch(nextJson);
        } else {
          await aiDirectorApi.updateTimeline(projectId, activeTimelineId, {
            tracks: updatedJsonTracks,
            audio_settings: nextAudioSettings,
          });
        }
        setRawTimelineJson(nextJson);
      } catch (err: any) {
        setError(err?.response?.data?.detail || err?.message || 'Failed to save mixer settings');
      } finally {
        setSaving(false);
      }
    },
    [projectId, activeTimelineId, rawTimelineJson, onTimelinePatch]
  );

  const handleTrackChange = (
    trackId: string,
    patch: Partial<Pick<MixerTrack, 'volume' | 'pan' | 'muted' | 'solo'>>,
    commit = false
  ) => {
    const nextTracks = tracks.map((t) => (t.id === trackId ? { ...t, ...patch } : t));
    setTracks(nextTracks);
    if (commit) {
      void persistAudioState(nextTracks, masterVolume, masterMuted);
    }
  };

  return (
    <div className="bg-gray-900 border border-gray-800 rounded-lg p-3 text-gray-200 space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-sm font-semibold text-white">Audio Track Mixer</h3>
          <p className="text-[11px] text-gray-400">Gain in true decibels (dBFS relative to unity)</p>
        </div>
        {saving && (
          <span className="text-[10px] text-blue-400 flex items-center gap-1">
            <Loader2 className="w-3 h-3 animate-spin" /> Saving
          </span>
        )}
      </div>

      {error && (
        <div className="p-2 rounded bg-rose-950/60 border border-rose-700/60 text-rose-300 text-xs flex items-center gap-1.5">
          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {!activeTimelineId ? (
        <p className="text-xs text-gray-400">Select a timeline to view audio tracks.</p>
      ) : loading ? (
        <div className="flex items-center gap-2 text-xs text-gray-400 py-2">
          <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading timeline tracks...
        </div>
      ) : (
        <div className="space-y-3">
          {tracks.length === 0 ? (
            <p className="text-xs text-gray-400">No audio tracks on this timeline yet.</p>
          ) : (
            tracks.map((track) => (
              <div key={track.id} className="bg-gray-800/70 border border-gray-700/70 rounded p-2.5 space-y-2">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium text-white truncate">
                    {track.label} <span className="text-gray-400 font-normal">({track.clipCount} clips)</span>
                  </span>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => handleTrackChange(track.id, { muted: !track.muted }, true)}
                      className={`px-1.5 py-0.5 rounded text-[10px] font-mono ${
                        track.muted ? 'bg-rose-700 text-white' : 'bg-gray-700 text-gray-300'
                      }`}
                    >
                      M
                    </button>
                    <button
                      type="button"
                      onClick={() => handleTrackChange(track.id, { solo: !track.solo }, true)}
                      className={`px-1.5 py-0.5 rounded text-[10px] font-mono ${
                        track.solo ? 'bg-amber-600 text-white' : 'bg-gray-700 text-gray-300'
                      }`}
                    >
                      S
                    </button>
                  </div>
                </div>

                <div className="flex items-center gap-2 text-xs">
                  <span className="w-10 text-[10px] text-gray-400">Gain</span>
                  <input
                    type="range"
                    aria-label={`${track.label} gain`}
                    min={0}
                    max={2}
                    step={0.05}
                    value={track.volume}
                    onChange={(e) => handleTrackChange(track.id, { volume: parseFloat(e.target.value) }, false)}
                    onMouseUp={() => void persistAudioState(tracks, masterVolume, masterMuted)}
                    onTouchEnd={() => void persistAudioState(tracks, masterVolume, masterMuted)}
                    className="flex-1 h-1.5 bg-gray-700 rounded cursor-pointer accent-blue-500"
                  />
                  <span className="w-16 text-right font-mono text-[11px] text-gray-300">
                    {track.muted ? 'Muted' : linearToDbLabel(track.volume)}
                  </span>
                </div>
              </div>
            ))
          )}

          {/* Master Bus */}
          <div className="bg-gray-950/80 border border-gray-700 rounded p-2.5 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-white">Master Bus</span>
              <button
                type="button"
                onClick={() => {
                  const nextMute = !masterMuted;
                  setMasterMuted(nextMute);
                  void persistAudioState(tracks, masterVolume, nextMute);
                }}
                className="text-gray-300 hover:text-white flex items-center gap-1 text-[11px]"
              >
                {masterMuted ? <VolumeX className="w-3.5 h-3.5 text-rose-400" /> : <Volume2 className="w-3.5 h-3.5" />}
                {masterMuted ? 'Muted' : linearToDbLabel(masterVolume)}
              </button>
            </div>
            <input
              type="range"
              aria-label="Master bus gain"
              min={0}
              max={2}
              step={0.05}
              value={masterVolume}
              onChange={(e) => setMasterVolume(parseFloat(e.target.value))}
              onMouseUp={() => void persistAudioState(tracks, masterVolume, masterMuted)}
              onTouchEnd={() => void persistAudioState(tracks, masterVolume, masterMuted)}
              className="w-full h-1.5 bg-gray-700 rounded cursor-pointer accent-emerald-500"
            />
          </div>
        </div>
      )}
    </div>
  );
};
