import React, { useState, useEffect, useCallback } from 'react';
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
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export const LumetriPanel: React.FC<LumetriPanelProps> = ({ projectId, activeTimelineId, className = '' }) => {
  const [exposure, setExposure] = useState(0);
  const [contrast, setContrast] = useState(0);
  const [highlights, setHighlights] = useState(0);
  const [shadows, setShadows] = useState(0);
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
      .catch((err: any) => console.error('Failed to load presets', err))
      .finally(() => setLoadingPresets(false));
  }, []);

  // Debounced sync of basic sliders to API via PATCH /projects/{id}/timelines/{timeline_id} (300ms)
  useEffect(() => {
    if (!projectId || !activeTimelineId) return;
    const timeout = setTimeout(() => {
      aiDirectorApi
        .updateTimeline(projectId, activeTimelineId, {
          color_grading: { exposure, contrast, highlights, shadows, lut },
        })
        .catch((err: any) => console.error('Failed to sync color', err));
    }, 300);
    return () => clearTimeout(timeout);
  }, [exposure, contrast, highlights, shadows, lut, projectId, activeTimelineId]);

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
    } catch (err: any) {
      setPresetError(err?.response?.data?.detail || 'Failed to apply preset.');
    } finally {
      setApplyingPreset(null);
    }
  }, [activeTimelineId]);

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
          <p className="text-xs text-red-400 mb-2">{presetError}</p>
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
      {/* Input LUT Selection (log conversion)                                */}
      {/* ------------------------------------------------------------------ */}
      <div className="mb-6">
        <label className="block text-sm font-medium text-gray-400 mb-2">Input LUT</label>
        <select aria-label="Input LUT"
          value={lut}
          onChange={(e) => setLut(e.target.value)}
          className="w-full bg-gray-800 border border-gray-700 rounded p-2 text-sm text-white focus:outline-none focus:border-blue-500 transition-colors"
        >
          <option value="none">None</option>
          <option value="alexa-v3">Alexa V3 to Rec.709</option>
          <option value="phantom">Phantom LOG</option>
          <option value="s-log3">Sony S-Log3</option>
          <option value="v-log">Panasonic V-Log</option>
        </select>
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
            onChange={(e) => setExposure(parseFloat(e.target.value))}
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
            onChange={(e) => setContrast(parseInt(e.target.value))}
            className="w-full h-1.5 bg-gray-700 rounded-lg appearance-none cursor-pointer accent-blue-500"
          />
        </div>

        {/* Highlights */}
        <div>
          <div className="flex justify-between mb-2">
            <label className="text-sm text-gray-400">Highlights</label>
            <span className="text-sm font-mono text-gray-300">{highlights}</span>
          </div>
          <input aria-label="Highlights"
            type="range"
            min="-100"
            max="100"
            value={highlights}
            onChange={(e) => setHighlights(parseInt(e.target.value))}
            className="w-full h-1.5 bg-gray-700 rounded-lg appearance-none cursor-pointer accent-blue-500"
          />
        </div>

        {/* Shadows */}
        <div>
          <div className="flex justify-between mb-2">
            <label className="text-sm text-gray-400">Shadows</label>
            <span className="text-sm font-mono text-gray-300">{shadows}</span>
          </div>
          <input aria-label="Shadows"
            type="range"
            min="-100"
            max="100"
            value={shadows}
            onChange={(e) => setShadows(parseInt(e.target.value))}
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
            if (projectId && activeTimelineId) {
              void aiDirectorApi.updateTimeline(projectId, activeTimelineId, {
                color_grading: {
                  exposure,
                  contrast,
                  highlights,
                  shadows,
                  lut,
                  color_wheels: wheelState,
                },
              });
            }
          }}
        />
      </div>
    </div>
  );
};
