import React, { useState, useEffect, useCallback, useRef } from 'react';
import type { TimelineJSON } from '@/lib/editor';
import { errorMessage } from '@/lib/api';
import { ColorWheels } from './ColorWheels';
import { aiDirectorApi } from '@/lib/api';
import { api } from '@/lib/api';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface LutPreset {
  name: string;
  brightness: number;
  contrast: number;
  saturation: number;
  temperature: string;
  description: string;
  icon: string;
}

interface LumetriPanelProps {
  projectId?: string;
  activeTimelineId?: string;
  className?: string;
  timelineJson?: TimelineJSON;
  onTimelinePatch?: (next: TimelineJSON) => Promise<void>;
  onTimelineRefresh?: () => void | Promise<unknown>;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export const LumetriPanel: React.FC<LumetriPanelProps> = ({ projectId, activeTimelineId, className = '', timelineJson, onTimelinePatch, onTimelineRefresh }) => {
  const [exposure, setExposure] = useState(0);
  const [contrast, setContrast] = useState(0);
  const [syncError, setSyncError] = useState<string | null>(null);
  const dirtyRef = useRef(false);
  const hydratedForRef = useRef<string | null>(null);
  const [lut, setLut] = useState('none');

  // Preset state
  const [presets, setPresets] = useState<LutPreset[]>([]);
  const [activePreset, setActivePreset] = useState<string | null>(null);
  const [suggestedPreset, setSuggestedPreset] = useState<string | null>(null);
  const [loadingPresets, setLoadingPresets] = useState(false);
  const [applyingPreset, setApplyingPreset] = useState<string | null>(null);
  const [suggestLoading, setSuggestLoading] = useState(false);
  const [presetError, setPresetError] = useState<string | null>(null);

  // Load presets on mount
  useEffect(() => {
    setLoadingPresets(true);
    api.get('/color/presets')
      .then((res: any) => setPresets(res.data.presets || []))
      .catch((err: any) => setPresetError(errorMessage(err, 'Color presets load nahi hue')))
      .finally(() => setLoadingPresets(false));
  }, []);

  // Hydrate from saved canonical color_settings once per timeline.
  // Opening the panel must never write defaults over saved settings.
  useEffect(() => {
    if (!activeTimelineId || hydratedForRef.current === activeTimelineId) return;
    hydratedForRef.current = activeTimelineId;
    dirtyRef.current = false;
    const cs = (timelineJson?.color_settings || {}) as Record<string, unknown>;
    if (typeof cs.exposure === 'number') setExposure(cs.exposure);
    else if (typeof cs.brightness === 'number') setExposure(cs.brightness / 0.25);
    if (typeof cs.contrast === 'number') {
      setContrast(cs.contrast <= 3 ? Math.round((cs.contrast - 1) * 100) : cs.contrast);
    }
    if (typeof cs.lut === 'string') setLut(cs.lut);
  }, [activeTimelineId, timelineJson]);

  const markDirty = () => { dirtyRef.current = true; };

  // Debounced sync ONLY after a user change, to canonical
  // timeline_json.color_settings (what the compiler reads), through the
  // parent so expected_version stays fresh.
  useEffect(() => {
    if (!dirtyRef.current || !timelineJson || !onTimelinePatch) return;
    const timeout = setTimeout(() => {
      dirtyRef.current = false;
      const next: TimelineJSON = {
        ...timelineJson,
        color_settings: {
          ...(timelineJson.color_settings || {}),
          exposure,
          brightness: Math.max(-1, Math.min(1, exposure * 0.25)),
          contrast: Math.max(0.1, Math.min(3, 1 + contrast / 100)),
        },
      };
      onTimelinePatch(next)
        .then(() => setSyncError(null))
        .catch((err: any) => setSyncError(errorMessage(err, 'Color save nahi hua')));
    }, 500);
    return () => clearTimeout(timeout);
  }, [exposure, contrast, lut, timelineJson, onTimelinePatch]);

  // Apply a named preset via API
  const handlePresetClick = useCallback(async (presetName: string) => {
    if (!activeTimelineId) {
      setPresetError('No active timeline selected.');
      return;
    }
    setPresetError(null);
    setApplyingPreset(presetName);
    try {
      await api.post('/color/apply-preset', {
        timeline_id: activeTimelineId,
        preset: presetName,
      });
      setActivePreset(presetName);
      await onTimelineRefresh?.();
    } catch (err: any) {
      setPresetError(err?.response?.data?.detail || 'Failed to apply preset.');
    } finally {
      setApplyingPreset(null);
    }
  }, [activeTimelineId, onTimelineRefresh]);

  // Rule-based preset picker (not AI): deterministic backend rules applied
  // to REAL shot analysis from the vision pipeline. No fabricated payload:
  // without analysed shots this reports an error and suggests nothing.
  const handleRuleBasedSuggest = useCallback(async () => {
    if (!activeTimelineId) {
      setPresetError('No active timeline selected.');
      return;
    }
    if (!projectId) {
      setPresetError('No project selected, so no shot analysis is available.');
      return;
    }
    setPresetError(null);
    setSuggestLoading(true);
    try {
      const vision: any = await aiDirectorApi.getVisionAnalysis(projectId);
      const shots: any[] = vision?.data?.analysis?.shots || [];
      if (!Array.isArray(shots) || shots.length === 0) {
        throw new Error(
          'No shot analysis available for this project yet; run vision analysis on real media first.',
        );
      }
      const brightnessValues = shots
        .map((shot) => shot.brightness_score)
        .filter((v) => typeof v === 'number' && Number.isFinite(v));
      const motionMap: Record<string, number> = {
        static: 0, low: 0.25, medium: 0.5, high: 0.85,
      };
      const motionValues = shots
        .map((shot) => motionMap[String(shot.motion_energy || '').toLowerCase()])
        .filter((v) => typeof v === 'number');
      if (brightnessValues.length === 0 || motionValues.length === 0) {
        throw new Error(
          'Shot analysis is missing brightness/motion measurements; no preset suggested.',
        );
      }
      const mean = (values: number[]) =>
        values.reduce((sum, v) => sum + v, 0) / values.length;
      const shotAnalysis = {
        // Vision brightness is 0-255; the rule endpoint expects 0-1.
        brightness_score: Math.max(0, Math.min(1, mean(brightnessValues) / 255)),
        motion_energy: mean(motionValues),
        is_talking_head:
          shots.filter((shot) => shot.shot_type === 'A-ROLL').length * 2 > shots.length,
        // temperature intentionally omitted: vision analysis does not measure it.
      };
      const res = await api.post('/color/suggest', {
        shot_analysis: shotAnalysis,
        timeline_id: activeTimelineId,
      });
      const suggested: string = res.data.suggested_preset;
      setSuggestedPreset(suggested);
      setActivePreset(suggested);
    } catch (err: any) {
      setPresetError(
        err?.response?.data?.detail || err?.message || 'Rule-based preset suggestion failed.',
      );
    } finally {
      setSuggestLoading(false);
    }
  }, [activeTimelineId, projectId]);

  return (
    <div className={`w-full bg-gray-900 border border-gray-800 rounded-lg p-3 overflow-y-auto flex flex-col text-gray-200 ${className}`}>
      <h2 className="text-xl font-bold mb-4 text-white">Lumetri Color</h2>

      {/* ------------------------------------------------------------------ */}
      {/* LUT Presets Section                                                 */}
      {/* ------------------------------------------------------------------ */}
      <div className="mb-6">
        <div className="flex items-center justify-between mb-2">
          <h3 className="text-sm font-semibold text-gray-300 uppercase tracking-wide">Presets</h3>
          <button
            onClick={handleRuleBasedSuggest}
            disabled={suggestLoading || !activeTimelineId}
            className="flex items-center gap-1 px-2 py-1 text-xs font-medium rounded bg-blue-600 hover:bg-blue-500 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
            title="Deterministic rules pick a preset from real shot analysis (not AI)"
          >
            {suggestLoading ? (
              <span className="animate-spin">⏳</span>
            ) : (
              <span>◎</span>
            )}
            Suggest from Shot Analysis
          </button>
        </div>

        {presetError && (
          <p role="alert" className="text-xs text-red-400 mb-2">{presetError}</p>
        )}
        {syncError && (
          <p role="alert" className="text-xs text-red-400 mb-2">{syncError}</p>
        )}

        {loadingPresets ? (
          <p className="text-xs text-gray-400">Loading presets…</p>
        ) : (
          <div className="grid grid-cols-1 gap-2">
            {presets.map((preset) => {
              const isActive = activePreset === preset.name;
              const isSuggested = suggestedPreset === preset.name;
              const isApplying = applyingPreset === preset.name;

              return (
                <button
                  key={preset.name}
                  onClick={() => handlePresetClick(preset.name)}
                  disabled={isApplying || !!applyingPreset}
                  className={[
                    'flex items-center gap-3 p-2.5 rounded-lg border text-left transition-all',
                    isActive
                      ? 'border-blue-500 bg-blue-900/40 ring-1 ring-blue-500'
                      : 'border-gray-700 bg-gray-800 hover:border-gray-500',
                    isSuggested && !isActive
                      ? 'ring-1 ring-yellow-400 border-yellow-600'
                      : '',
                    'disabled:opacity-50 disabled:cursor-not-allowed',
                  ].join(' ')}
                >
                  <span className="text-lg">{preset.icon}</span>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-1">
                      <span className="text-sm font-medium text-white capitalize">
                        {preset.name.replace(/_/g, ' ')}
                      </span>
                      {isSuggested && (
                        <span className="text-xs bg-yellow-600 text-yellow-100 px-1 rounded">
                          Rule-based pick
                        </span>
                      )}
                    </div>
                    <span className="text-xs text-gray-400 truncate">{preset.description}</span>
                  </div>
                  {isApplying && <span className="text-xs animate-spin">⏳</span>}
                  {isActive && !isApplying && <span className="text-blue-400">✓</span>}
                </button>
              );
            })}
          </div>
        )}
      </div>


      {/* ------------------------------------------------------------------ */}
      {/* Basic Correction Sliders                                            */}
      {/* ------------------------------------------------------------------ */}
      <div className="space-y-6 border-t border-gray-800 pt-6 mb-6">
        <h3 className="text-lg font-semibold text-white">Basic Correction</h3>

        {/* Exposure */}
        <div>
          <div className="flex justify-between mb-2">
            <label className="text-sm text-gray-400">Exposure</label>
            <span className="text-sm font-mono text-gray-300">{exposure.toFixed(1)}</span>
          </div>
          <input aria-label="Exposure"
            type="range"
            min="-5"
            max="5"
            step="0.1"
            value={exposure}
            onChange={(e) => { markDirty(); setExposure(parseFloat(e.target.value)); }}
            className="w-full h-1.5 bg-gray-700 rounded-lg appearance-none cursor-pointer accent-blue-500"
          />
        </div>

        {/* Contrast */}
        <div>
          <div className="flex justify-between mb-2">
            <label className="text-sm text-gray-400">Contrast</label>
            <span className="text-sm font-mono text-gray-300">{contrast}</span>
          </div>
          <input aria-label="Contrast"
            type="range"
            min="-100"
            max="100"
            value={contrast}
            onChange={(e) => { markDirty(); setContrast(parseInt(e.target.value)); }}
            className="w-full h-1.5 bg-gray-700 rounded-lg appearance-none cursor-pointer accent-blue-500"
          />
        </div>

      </div>

      {/* ------------------------------------------------------------------ */}
      {/* Color Wheels Section                                                */}
      {/* ------------------------------------------------------------------ */}
      <div className="border-t border-gray-800 pt-6">
        <ColorWheels
          activeTimelineId={activeTimelineId}
          exposure={exposure}
          contrast={contrast}
          onChange={(wheelState) => {
            if (timelineJson && onTimelinePatch) {
              void onTimelinePatch({
                ...timelineJson,
                color_settings: {
                  ...(timelineJson.color_settings || {}),
                  exposure,
                  brightness: Math.max(-1, Math.min(1, exposure * 0.25)),
                  contrast: Math.max(0.1, Math.min(3, 1 + contrast / 100)),
                  color_wheels: wheelState,
                },
              }).catch((err: any) =>
                setSyncError(errorMessage(err, 'Color wheels save nahi hue')));
            }
          }}
        />
      </div>
    </div>
  );
};
