'use client';

import React, { useState, useEffect, useCallback, useRef } from 'react';
import { effectsApi, errorMessage } from '@/lib/api';
import { clipProperties, patchClipProperties, type TimelineJSON } from '@/lib/editor';
import { Sparkles, Sliders, Zap, Film, Gauge, Eye, Check, Trash2, Plus, RefreshCw } from 'lucide-react';

export interface EffectsPanelProps {
  projectId?: string;
  activeTimelineId?: string;
  clipId?: string;
  selectedClipId?: string;
  timelineJson?: TimelineJSON;
  onTimelinePatch?: (next: TimelineJSON) => Promise<void>;
  onTimelineRefresh?: () => void | Promise<unknown>;
}

interface ActiveEffectItem {
  id: string;
  timeline_id: string;
  clip_id: string;
  effect_type: string;
  intensity?: number;
  parameters?: Record<string, any>;
}

interface EffectPreset {
  id: string;
  name: string;
  effect_type: string;
  intensity: number;
  params?: Record<string, any>;
  description?: string;
}

const EFFECT_TYPES = [
  { id: 'blur', name: 'Gaussian Blur', defaultIntensity: 4, min: 1, max: 20, step: 1, unit: 'px' },
  { id: 'sharpen', name: 'Sharpen / Clarity', defaultIntensity: 1.5, min: 0.2, max: 5.0, step: 0.1, unit: 'x' },
  { id: 'vignette', name: 'Cinematic Vignette', defaultIntensity: 0.6, min: 0.1, max: 1.0, step: 0.05, unit: '' },
  { id: 'glow', name: 'Bloom Glow', defaultIntensity: 10, min: 2, max: 30, step: 1, unit: 'px' },
  { id: 'film_grain', name: 'Film Grain', defaultIntensity: 25, min: 5, max: 80, step: 5, unit: '' },
  { id: 'speed_ramp', name: 'Speed Factor', defaultIntensity: 1.0, min: 0.25, max: 4.0, step: 0.25, unit: 'x' },
];

export const EffectsPanel: React.FC<EffectsPanelProps> = ({
  projectId,
  activeTimelineId,
  clipId,
  selectedClipId,
  timelineJson,
  onTimelinePatch,
  onTimelineRefresh,
}) => {
  const effectiveClipId = selectedClipId || clipId;
  const [activeTab, setActiveTab] = useState<'effects' | 'presets' | 'transitions' | 'chroma' | 'speed'>('effects');

  // Active clip effects
  const [activeEffects, setActiveEffects] = useState<ActiveEffectItem[]>([]);
  const [isLoadingEffects, setIsLoadingEffects] = useState(false);
  const [presets, setPresets] = useState<EffectPreset[]>([]);

  // Apply new effect state
  const [selectedEffectType, setSelectedEffectType] = useState('blur');
  const [effectIntensity, setEffectIntensity] = useState(4);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Transition state
  const [transitionType, setTransitionType] = useState('crossfade');
  const [transitionDuration, setTransitionDuration] = useState(1.0);

  // Filters state (legacy sliders fallback)
  const [blur, setBlur] = useState(0);
  const [sharpen, setSharpen] = useState(0);
  const [vignette, setVignette] = useState(0);
  const [glow, setGlow] = useState(0);

  // Chroma Key state
  const [chromaEnabled, setChromaEnabled] = useState(false);
  const [chromaColor, setChromaColor] = useState('#00FF00');
  const [chromaSimilarity, setChromaSimilarity] = useState(0.3);
  const [chromaBlend, setChromaBlend] = useState(0.1);

  // Speed state
  const [speedMultiplier, setSpeedMultiplier] = useState(1.0);

  // Status feedback
  const [isSynced, setIsSynced] = useState(true);

  // Load effect presets on mount
  useEffect(() => {
    effectsApi
      .getPresets()
      .then((res: any) => {
        if (res.data?.presets) {
          setPresets(res.data.presets);
        }
      })
      .catch((err: any) => setStatusMsg(errorMessage(err, 'Effect presets load nahi hue')));
  }, []);

  // Load active effects for effectiveClipId
  const loadActiveEffects = useCallback(async () => {
    if (!effectiveClipId) {
      setActiveEffects([]);
      return;
    }
    setIsLoadingEffects(true);
    try {
      const res = await effectsApi.getClipEffects(effectiveClipId);
      if (res.data?.effects) {
        setActiveEffects(res.data.effects);
      }
    } catch (err: any) {
      setStatusMsg(errorMessage(err, 'Clip effects load nahi hue'));
    } finally {
      setIsLoadingEffects(false);
    }
  }, [effectiveClipId]);

  useEffect(() => {
    void loadActiveEffects();
  }, [loadActiveEffects]);

  // Update default intensity when selected effect type changes
  const handleEffectTypeChange = (typeId: string) => {
    setSelectedEffectType(typeId);
    const cfg = EFFECT_TYPES.find((e) => e.id === typeId);
    if (cfg) {
      setEffectIntensity(cfg.defaultIntensity);
    }
  };

  // Apply new effect to selected clip
  const handleApplyEffect = async () => {
    if (!effectiveClipId) {
      setStatusMsg('Please select a clip on the timeline first');
      return;
    }
    setStatusMsg('Applying effect...');
    try {
      await effectsApi.apply({
        clip_id: effectiveClipId,
        effect_type: selectedEffectType,
        intensity: effectIntensity,
        timeline_id: activeTimelineId,
      });
      setStatusMsg('Effect applied!');
      loadActiveEffects();
      await onTimelineRefresh?.();
      setTimeout(() => setStatusMsg(null), 2500);
    } catch (err: any) {
      setStatusMsg(`Error: ${err.message}`);
    }
  };

  // Apply preset directly
  const handleApplyPreset = async (preset: EffectPreset) => {
    if (!effectiveClipId) {
      setStatusMsg('Select a clip first to apply preset');
      return;
    }
    setStatusMsg(`Applying ${preset.name}...`);
    try {
      await effectsApi.apply({
        clip_id: effectiveClipId,
        effect_type: preset.effect_type,
        intensity: preset.intensity,
        params: preset.params,
        timeline_id: activeTimelineId,
      });
      setStatusMsg(`Applied ${preset.name}!`);
      loadActiveEffects();
      await onTimelineRefresh?.();
      setTimeout(() => setStatusMsg(null), 2500);
    } catch (err: any) {
      setStatusMsg(`Error: ${err.message}`);
    }
  };

  // Delete an active effect
  const handleDeleteEffect = async (effectId: string) => {
    try {
      await effectsApi.deleteEffect(effectId);
      loadActiveEffects();
      await onTimelineRefresh?.();
    } catch (err: any) {
      setStatusMsg(errorMessage(err, 'Effect delete nahi hua'));
    }
  };

  // Adjust intensity of existing active effect
  const handleUpdateIntensity = async (effect: ActiveEffectItem, newIntensity: number) => {
    // Update local state immediately for smooth slider feel
    setActiveEffects((prev) =>
      prev.map((e) => (e.id === effect.id ? { ...e, intensity: newIntensity } : e))
    );
    try {
      await effectsApi.apply({
        clip_id: effect.clip_id,
        effect_type: effect.effect_type,
        intensity: newIntensity,
        timeline_id: activeTimelineId,
      });
      await onTimelineRefresh?.();
    } catch (err: any) {
      // Roll back the optimistic slider and say so.
      setActiveEffects((prev) =>
        prev.map((e) => (e.id === effect.id ? { ...e, intensity: effect.intensity } : e)));
      setStatusMsg(errorMessage(err, 'Intensity save nahi hui'));
    }
  };

  // Hydrate legacy sliders from the selected clip's canonical
  // properties; opening the panel writes nothing.
  const dirtyRef = useRef(false);
  const hydratedForRef = useRef<string | null>(null);
  useEffect(() => {
    if (!effectiveClipId || hydratedForRef.current === effectiveClipId) return;
    hydratedForRef.current = effectiveClipId;
    dirtyRef.current = false;
    const props = clipProperties(timelineJson, effectiveClipId);
    const fx = Array.isArray(props.effects) ? props.effects as any[] : [];
    const find = (t: string) => fx.find(e =>
      String(e.type || e.effect_type || '').toLowerCase() === t)?.intensity;
    setBlur(find('blur') ?? 0);
    setSharpen(find('sharpen') ?? 0);
    setVignette(find('vignette') ?? 0);
    setGlow(find('glow') ?? 0);
    const tr = props.transition as any;
    if (tr?.type) setTransitionType(tr.type);
    if (typeof tr?.duration === 'number') setTransitionDuration(tr.duration);
    const ck = props.chroma_key as any;
    setChromaEnabled(Boolean(ck));
    if (ck?.color) setChromaColor(ck.color);
    if (typeof ck?.similarity === 'number') setChromaSimilarity(ck.similarity);
    if (typeof ck?.blend === 'number') setChromaBlend(ck.blend);
    if (typeof props.speed === 'number') setSpeedMultiplier(props.speed);
  }, [effectiveClipId, timelineJson]);

  const markDirty = () => { dirtyRef.current = true; setIsSynced(false); };

  // User-change-only sync to canonical clip.properties.* — the only
  // locations the render compiler reads.
  useEffect(() => {
    if (!dirtyRef.current) return;
    if (!effectiveClipId || !timelineJson || !onTimelinePatch) {
      setStatusMsg('Pehle timeline par ek clip select karo');
      return;
    }
    const timeout = setTimeout(() => {
      dirtyRef.current = false;
      const props = clipProperties(timelineJson, effectiveClipId);
      const kept = (Array.isArray(props.effects) ? props.effects as any[] : [])
        .filter(e => !['blur', 'sharpen', 'vignette', 'glow']
          .includes(String(e.type || e.effect_type || '').toLowerCase()));
      const sliderFx = [
        ['blur', blur], ['sharpen', sharpen],
        ['vignette', vignette], ['glow', glow],
      ].filter(([, v]) => Number(v) > 0)
        .map(([type, intensity]) => ({ type, intensity }));
      try {
        const next = patchClipProperties(timelineJson, effectiveClipId, {
          effects: [...kept, ...sliderFx],
          transition: { type: transitionType, duration: transitionDuration },
          chroma_key: chromaEnabled
            ? { color: chromaColor, similarity: chromaSimilarity, blend: chromaBlend }
            : null,
          speed: speedMultiplier,
        });
        onTimelinePatch(next)
          .then(() => setIsSynced(true))
          .catch((err: any) => {
            setIsSynced(false);
            setStatusMsg(errorMessage(err, 'Effects save nahi hue'));
          });
      } catch (err: any) {
        setStatusMsg(errorMessage(err, 'Effects save nahi hue'));
      }
    }, 800);
    return () => clearTimeout(timeout);
  }, [effectiveClipId, timelineJson, onTimelinePatch, transitionType,
      transitionDuration, blur, sharpen, vignette, glow, chromaEnabled,
      chromaColor, chromaSimilarity, chromaBlend, speedMultiplier]);

  const TRANSITIONS = [
    { id: 'crossfade', name: 'Crossfade', desc: 'Smooth dissolve blend' },
    { id: 'fade', name: 'Fade to Black', desc: 'Dip to black transition' },
    { id: 'wipeleft', name: 'Wipe Left', desc: 'Linear wipe to left' },
    { id: 'wiperight', name: 'Wipe Right', desc: 'Linear wipe to right' },
    { id: 'slideup', name: 'Slide Up', desc: 'Push from bottom' },
    { id: 'zoomin', name: 'Zoom In', desc: 'Dynamic scale burst' },
    { id: 'dissolve', name: 'Dissolve', desc: 'Granular dissolve' },
    { id: 'pixelize', name: 'Pixelize', desc: 'Digital pixelation' },
    { id: 'hblur', name: 'Motion Blur', desc: 'Directional blur wipe' },
    { id: 'glitch', name: 'Cyber Glitch', desc: 'RGB displacement glitch' },
  ];

  const currentConfig = EFFECT_TYPES.find((e) => e.id === selectedEffectType) || EFFECT_TYPES[0];

  return (
    <div className="flex flex-col w-64 h-full bg-gray-900 text-gray-200 border-l border-gray-800 text-xs overflow-hidden">
      {/* Header */}
      <div className="p-3 border-b border-gray-800 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-primary-400" />
          <span className="font-semibold text-white tracking-wider uppercase text-[11px]">FX & Effects</span>
        </div>
        <div className="flex items-center gap-1 text-[10px] text-gray-400">
          <span className={`w-1.5 h-1.5 rounded-full ${isSynced ? 'bg-emerald-500' : 'bg-amber-500 animate-pulse'}`} />
          {isSynced ? 'Synced' : 'Saving...'}
        </div>
      </div>

      {/* Tabs */}
      <div className="grid grid-cols-5 border-b border-gray-800 text-[10px] bg-gray-950/50">
        <button
          onClick={() => setActiveTab('effects')}
          className={`py-2 px-1 text-center font-medium border-b-2 transition-colors ${
            activeTab === 'effects'
              ? 'border-primary-500 text-primary-400 bg-gray-800/40'
              : 'border-transparent text-gray-400 hover:text-gray-200'
          }`}
        >
          Active FX
        </button>
        <button
          onClick={() => setActiveTab('presets')}
          className={`py-2 px-1 text-center font-medium border-b-2 transition-colors ${
            activeTab === 'presets'
              ? 'border-primary-500 text-primary-400 bg-gray-800/40'
              : 'border-transparent text-gray-400 hover:text-gray-200'
          }`}
        >
          Presets
        </button>
        <button
          onClick={() => setActiveTab('transitions')}
          className={`py-2 px-1 text-center font-medium border-b-2 transition-colors ${
            activeTab === 'transitions'
              ? 'border-primary-500 text-primary-400 bg-gray-800/40'
              : 'border-transparent text-gray-400 hover:text-gray-200'
          }`}
        >
          Transition
        </button>
        <button
          onClick={() => setActiveTab('chroma')}
          className={`py-2 px-1 text-center font-medium border-b-2 transition-colors ${
            activeTab === 'chroma'
              ? 'border-primary-500 text-primary-400 bg-gray-800/40'
              : 'border-transparent text-gray-400 hover:text-gray-200'
          }`}
        >
          Chroma
        </button>
        <button
          onClick={() => setActiveTab('speed')}
          className={`py-2 px-1 text-center font-medium border-b-2 transition-colors ${
            activeTab === 'speed'
              ? 'border-primary-500 text-primary-400 bg-gray-800/40'
              : 'border-transparent text-gray-400 hover:text-gray-200'
          }`}
        >
          Speed
        </button>
      </div>

      {statusMsg && (
        <div className="bg-primary-950/80 border-b border-primary-800 px-3 py-1 text-[10px] text-primary-300">
          {statusMsg}
        </div>
      )}

      {/* Tab Contents */}
      <div className="flex-1 overflow-y-auto p-3 space-y-4">
        {/* ACTIVE EFFECTS TAB */}
        {activeTab === 'effects' && (
          <div className="space-y-4">
            {/* Selected Clip Notice */}
            <div className="flex items-center justify-between text-[10px] text-gray-400 pb-1 border-b border-gray-800">
              <span>Target: {effectiveClipId ? `Clip ${effectiveClipId.slice(0, 8)}...` : 'No clip selected'}</span>
              {effectiveClipId && (
                <button onClick={loadActiveEffects} className="text-primary-400 hover:underline flex items-center gap-0.5">
                  <RefreshCw className="w-2.5 h-2.5" /> Refresh
                </button>
              )}
            </div>

            {/* Apply New Effect Card */}
            <div className="p-2.5 bg-gray-800/70 rounded-lg border border-gray-700/60 space-y-2.5">
              <span className="font-semibold text-white text-[11px] block">Apply Effect</span>
              <div>
                <label className="text-gray-400 block mb-1">Effect Type</label>
                <select aria-label="Effect Type"
                  className="w-full bg-gray-900 border border-gray-700 rounded px-2 py-1 text-xs text-white"
                  value={selectedEffectType}
                  onChange={(e) => handleEffectTypeChange(e.target.value)}
                >
                  {EFFECT_TYPES.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <div className="flex justify-between mb-1">
                  <span className="text-gray-400">Intensity</span>
                  <span className="font-mono text-[10px] text-primary-400">
                    {effectIntensity} {currentConfig.unit}
                  </span>
                </div>
                <input
                  type="range"
                  min={currentConfig.min}
                  max={currentConfig.max}
                  step={currentConfig.step}
                  aria-label="Effect intensity" value={effectIntensity}
                  onChange={(e) => setEffectIntensity(parseFloat(e.target.value))}
                  className="w-full accent-primary-500"
                />
              </div>

              <button
                onClick={handleApplyEffect}
                disabled={!effectiveClipId}
                className="w-full py-1.5 bg-primary-600 hover:bg-primary-500 disabled:bg-gray-700 text-white rounded font-medium text-xs flex items-center justify-center gap-1.5 transition-colors"
              >
                <Plus className="w-3.5 h-3.5" /> Apply to Clip
              </button>
            </div>

            {/* Active Effects List */}
            <div className="space-y-2">
              <span className="text-[10px] uppercase tracking-wider text-gray-400 block">
                Active Effects ({activeEffects.length})
              </span>

              {isLoadingEffects ? (
                <div className="text-center py-3 text-gray-400">Loading effects...</div>
              ) : activeEffects.length === 0 ? (
                <div className="text-center py-5 text-gray-400 text-[11px]">
                  No effects applied to this clip yet.
                </div>
              ) : (
                activeEffects.map((eff) => {
                  const cfg = EFFECT_TYPES.find((e) => e.id === eff.effect_type.toLowerCase()) || {
                    min: 0,
                    max: 100,
                    step: 1,
                    unit: '',
                  };
                  const intensityVal = eff.intensity ?? eff.parameters?.intensity ?? 1;

                  return (
                    <div
                      key={eff.id}
                      className="p-2 bg-gray-800/80 rounded border border-gray-700/70 space-y-1.5"
                    >
                      <div className="flex items-center justify-between">
                        <span className="px-1.5 py-0.5 bg-primary-950 text-primary-300 font-mono rounded text-[10px] uppercase font-semibold">
                          {eff.effect_type}
                        </span>
                        <button
                          onClick={() => handleDeleteEffect(eff.id)}
                          className="p-1 text-red-400 hover:text-red-300 hover:bg-red-950/40 rounded transition-colors"
                          title="Remove Effect"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>

                      {/* Real-time Intensity Slider */}
                      <div>
                        <div className="flex justify-between text-[10px] text-gray-400 mb-0.5">
                          <span>Intensity</span>
                          <span className="font-mono text-white">
                            {intensityVal} {cfg.unit}
                          </span>
                        </div>
                        <input
                          type="range"
                          min={cfg.min}
                          max={cfg.max}
                          step={cfg.step}
                          aria-label="Effect intensity" value={intensityVal}
                          onChange={(e) => handleUpdateIntensity(eff, parseFloat(e.target.value))}
                          className="w-full accent-primary-500"
                        />
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}

        {/* PRESETS TAB */}
        {activeTab === 'presets' && (
          <div className="space-y-2">
            <span className="text-[10px] uppercase tracking-wider text-gray-400 block mb-1">
              Built-In FX Presets
            </span>
            {presets.map((p) => (
              <button
                key={p.id}
                onClick={() => handleApplyPreset(p)}
                disabled={!effectiveClipId}
                className="w-full text-left p-2 rounded bg-gray-800/70 hover:bg-gray-800 border border-gray-700/60 disabled:opacity-50 transition-colors space-y-0.5"
              >
                <div className="flex items-center justify-between">
                  <span className="font-medium text-white text-xs">{p.name}</span>
                  <span className="text-[10px] font-mono px-1 py-0.2 bg-primary-900/60 text-primary-300 rounded uppercase">
                    {p.effect_type}
                  </span>
                </div>
                {p.description && <p className="text-[10px] text-gray-400">{p.description}</p>}
              </button>
            ))}
          </div>
        )}

        {/* TRANSITIONS TAB */}
        {activeTab === 'transitions' && (
          <div className="space-y-4">
            <div>
              <label className="text-gray-400 block mb-1">Duration: {transitionDuration.toFixed(1)}s</label>
              <input aria-label="Duration"
                type="range"
                min="0.2"
                max="2.0"
                step="0.1"
                value={transitionDuration}
                onChange={(e) => { markDirty(); setTransitionDuration(parseFloat(e.target.value)); }}
                className="w-full accent-primary-500"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-[10px] uppercase tracking-wider text-gray-400 block">Transition Presets</label>
              <div className="space-y-1">
                {TRANSITIONS.map((t) => (
                  <button
                    key={t.id}
                    onClick={() => { markDirty(); setTransitionType(t.id); }}
                    className={`w-full text-left p-2 rounded flex items-center justify-between transition-colors ${
                      transitionType === t.id
                        ? 'bg-primary-900/40 border border-primary-500 text-white'
                        : 'bg-gray-800/60 hover:bg-gray-800 text-gray-300 border border-transparent'
                    }`}
                  >
                    <div>
                      <div className="font-medium text-xs leading-none">{t.name}</div>
                      <div className="text-[10px] text-gray-400 mt-0.5">{t.desc}</div>
                    </div>
                    {transitionType === t.id && <Check className="w-3.5 h-3.5 text-primary-400" />}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* CHROMA KEY TAB */}
        {activeTab === 'chroma' && (
          <div className="space-y-4">
            <div className="flex items-center justify-between p-2 bg-gray-800/80 rounded border border-gray-700">
              <span className="font-medium text-white">Enable Green Screen</span>
              <input
                type="checkbox"
                aria-label="Enable green screen" checked={chromaEnabled}
                onChange={(e) => { markDirty(); setChromaEnabled(e.target.checked); }}
                className="w-4 h-4 accent-primary-500 cursor-pointer rounded"
              />
            </div>

            {chromaEnabled && (
              <div className="space-y-3 pt-1 animate-fadeIn">
                <div>
                  <label className="text-gray-400 block mb-1">Key Color</label>
                  <div className="flex items-center gap-2 bg-gray-800 p-1.5 rounded border border-gray-700">
                    <input aria-label="Key Color"
                      type="color"
                      value={chromaColor}
                      onChange={(e) => { markDirty(); setChromaColor(e.target.value); }}
                      className="w-6 h-6 rounded bg-transparent border-0 cursor-pointer"
                    />
                    <span className="font-mono uppercase text-xs">{chromaColor}</span>
                  </div>
                </div>

                <div>
                  <div className="flex justify-between mb-1">
                    <span className="text-gray-400">Similarity Threshold</span>
                    <span className="font-mono text-[10px]">{Math.round(chromaSimilarity * 100)}%</span>
                  </div>
                  <input
                    type="range"
                    min="0.05"
                    max="0.8"
                    step="0.05"
                    aria-label="Similarity threshold" value={chromaSimilarity}
                    onChange={(e) => { markDirty(); setChromaSimilarity(parseFloat(e.target.value)); }}
                    className="w-full accent-primary-500"
                  />
                </div>

                <div>
                  <div className="flex justify-between mb-1">
                    <span className="text-gray-400">Edge Smoothness / Blend</span>
                    <span className="font-mono text-[10px]">{Math.round(chromaBlend * 100)}%</span>
                  </div>
                  <input
                    type="range"
                    min="0.0"
                    max="0.5"
                    step="0.02"
                    aria-label="Edge smoothness" value={chromaBlend}
                    onChange={(e) => { markDirty(); setChromaBlend(parseFloat(e.target.value)); }}
                    className="w-full accent-primary-500"
                  />
                </div>
              </div>
            )}
          </div>
        )}

        {/* SPEED TAB */}
        {activeTab === 'speed' && (
          <div className="space-y-4">
            <div className="flex justify-between items-center mb-2">
              <span className="text-gray-400">Playback Speed:</span>
              <span className="text-sm font-bold text-primary-400 font-mono">{speedMultiplier}x</span>
            </div>

            <div className="grid grid-cols-3 gap-1.5">
              {[
                { label: '0.25x (Slow)', val: 0.25 },
                { label: '0.5x (Half)', val: 0.5 },
                { label: '1.0x (Normal)', val: 1.0 },
                { label: '1.5x (Fast)', val: 1.5 },
                { label: '2.0x (2x)', val: 2.0 },
                { label: '4.0x (Hyper)', val: 4.0 },
              ].map((s) => (
                <button
                  key={s.val}
                  onClick={() => { markDirty(); setSpeedMultiplier(s.val); }}
                  className={`p-2 rounded text-center font-medium transition-colors ${
                    speedMultiplier === s.val
                      ? 'bg-primary-600 text-white font-bold'
                      : 'bg-gray-800 text-gray-300 hover:bg-gray-700'
                  }`}
                >
                  <div className="text-[11px]">{s.val}x</div>
                </button>
              ))}
            </div>

            <div className="pt-2">
              <input
                type="range"
                min="0.2"
                max="4.0"
                step="0.1"
                aria-label="Speed multiplier" value={speedMultiplier}
                onChange={(e) => { markDirty(); setSpeedMultiplier(parseFloat(e.target.value)); }}
                className="w-full accent-primary-500"
              />
              <div className="flex justify-between text-[10px] text-gray-400 mt-1">
                <span>0.2x (Super Slow)</span>
                <span>4.0x (Hyperlapse)</span>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
