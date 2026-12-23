import React, { useState, useEffect } from 'react';
import { aiDirectorApi, compositingApi } from '@/lib/api';

export interface TransformState {
  scale: number;
  positionX: number;
  positionY: number;
  rotation: number;
  opacity: number;
  blendMode: string;
}

export interface TransformPanelProps {
  initialState?: Partial<TransformState>;
  onChange?: (state: TransformState) => void;
  projectId?: string;
  activeTimelineId?: string;
  clipId?: string;
  selectedClipId?: string;
}

const BLEND_MODES = [
  { value: 'normal', label: 'Normal' },
  { value: 'multiply', label: 'Multiply' },
  { value: 'screen', label: 'Screen' },
  { value: 'overlay', label: 'Overlay' },
  { value: 'darken', label: 'Darken' },
  { value: 'lighten', label: 'Lighten' },
  { value: 'soft_light', label: 'Soft Light' },
  { value: 'hard_light', label: 'Hard Light' },
];

export const TransformPanel: React.FC<TransformPanelProps> = ({
  initialState,
  onChange,
  projectId,
  activeTimelineId,
  clipId,
  selectedClipId,
}) => {
  const effectiveClipId = selectedClipId || clipId;

  const [state, setState] = useState<TransformState>({
    scale: initialState?.scale ?? 100,
    positionX: initialState?.positionX ?? 0,
    positionY: initialState?.positionY ?? 0,
    rotation: initialState?.rotation ?? 0,
    opacity: initialState?.opacity ?? 100,
    blendMode: initialState?.blendMode ?? 'normal',
  });

  const [isSaving, setIsSaving] = useState(false);

  // Fetch compositing settings when effectiveClipId changes
  useEffect(() => {
    if (!effectiveClipId) return;

    compositingApi
      .getClipCompositing(effectiveClipId)
      .then((res: any) => {
        const data = res.data;
        if (data) {
          setState((prev) => ({
            ...prev,
            opacity: data.opacity !== undefined ? Math.round(data.opacity * 100) : prev.opacity,
            blendMode: data.blend_mode || prev.blendMode,
            positionX: data.position_x !== undefined ? data.position_x : prev.positionX,
            positionY: data.position_y !== undefined ? data.position_y : prev.positionY,
            scale: data.scale_x !== undefined ? Math.round(data.scale_x * 100) : prev.scale,
            rotation: data.rotation !== undefined ? data.rotation : prev.rotation,
          }));
        }
      })
      .catch((err: any) => console.warn('No saved compositing state for clip:', err));
  }, [effectiveClipId]);

  // Sync compositing state to compositing API and timeline
  useEffect(() => {
    const timeout = setTimeout(async () => {
      // 1. Sync directly to compositing API if clipId is present
      if (effectiveClipId) {
        setIsSaving(true);
        try {
          await compositingApi.applyBlendMode({
            clip_id: effectiveClipId,
            blend_mode: state.blendMode,
            opacity: state.opacity / 100,
          });
        } catch (err: any) {
          console.error('Failed to sync compositing API:', err);
        } finally {
          setIsSaving(false);
        }
      }

      // 2. Sync to active timeline via aiDirectorApi if project/timeline available
      if (projectId && activeTimelineId) {
        aiDirectorApi
          .updateTimeline(projectId, activeTimelineId, {
            transform: state,
          })
          .catch((err: any) => console.error('Failed to sync transform to timeline:', err));
      }
    }, 500);

    return () => clearTimeout(timeout);
  }, [state, effectiveClipId, projectId, activeTimelineId]);

  const handleChange = (key: keyof TransformState, value: string | number) => {
    const newState = { ...state, [key]: value };
    setState(newState);
    onChange?.(newState);
  };

  return (
    <div className="flex flex-col w-64 h-full bg-gray-900 text-gray-200 border-l border-gray-800 p-4 space-y-6 overflow-y-auto">
      <div className="flex items-center justify-between">
        <div className="text-sm font-semibold tracking-wider text-gray-400 uppercase">Transform</div>
        {isSaving && <span className="text-[10px] text-amber-400 animate-pulse">Saving...</span>}
      </div>

      {/* Position */}
      <div className="space-y-3">
        <label className="text-xs text-gray-400">Position</label>
        <div className="flex space-x-2">
          <div className="flex-1 flex items-center bg-gray-800 rounded px-2 focus-within:ring-1 focus-within:ring-blue-500">
            <span className="text-gray-400 text-xs w-4">X</span>
            <input aria-label="Position X"
              type="number"
              className="w-full bg-transparent text-sm text-right outline-none p-1"
              value={state.positionX}
              onChange={(e) => handleChange('positionX', Number(e.target.value))}
            />
          </div>
          <div className="flex-1 flex items-center bg-gray-800 rounded px-2 focus-within:ring-1 focus-within:ring-blue-500">
            <span className="text-gray-400 text-xs w-4">Y</span>
            <input
              type="number"
              className="w-full bg-transparent text-sm text-right outline-none p-1"
              aria-label="Position Y" value={state.positionY}
              onChange={(e) => handleChange('positionY', Number(e.target.value))}
            />
          </div>
        </div>
      </div>

      {/* Scale */}
      <div className="space-y-2">
        <div className="flex justify-between">
          <label className="text-xs text-gray-400">Scale</label>
          <span className="text-xs">{state.scale}%</span>
        </div>
        <input aria-label="Scale"
          type="range"
          min="0"
          max="200"
          className="w-full accent-blue-500"
          value={state.scale}
          onChange={(e) => handleChange('scale', Number(e.target.value))}
        />
      </div>

      {/* Rotation */}
      <div className="space-y-2">
        <div className="flex justify-between items-center bg-gray-800 rounded px-2 focus-within:ring-1 focus-within:ring-blue-500">
          <label className="text-xs text-gray-400 py-1">Rotation</label>
          <div className="flex items-center">
            <input aria-label="Rotation"
              type="number"
              className="w-16 bg-transparent text-sm text-right outline-none p-1"
              value={state.rotation}
              onChange={(e) => handleChange('rotation', Number(e.target.value))}
            />
            <span className="text-gray-400 text-xs ml-1">°</span>
          </div>
        </div>
      </div>

      <div className="border-t border-gray-800 my-4"></div>

      <div className="text-sm font-semibold tracking-wider text-gray-400 uppercase mb-2">Compositing</div>

      {/* Opacity Slider */}
      <div className="space-y-2">
        <div className="flex justify-between">
          <label className="text-xs text-gray-400">Opacity</label>
          <span className="text-xs font-mono">{state.opacity}%</span>
        </div>
        <input aria-label="Opacity"
          type="range"
          min="0"
          max="100"
          className="w-full accent-blue-500"
          value={state.opacity}
          onChange={(e) => handleChange('opacity', Number(e.target.value))}
        />
      </div>

      {/* Blend Mode Dropdown — 8 Options */}
      <div className="space-y-2">
        <label className="text-xs text-gray-400">Blend Mode</label>
        <select aria-label="Blend Mode"
          className="w-full bg-gray-800 text-sm rounded outline-none p-2 appearance-none focus:ring-1 focus:ring-blue-500"
          value={state.blendMode}
          onChange={(e) => handleChange('blendMode', e.target.value)}
        >
          {BLEND_MODES.map((mode) => (
            <option key={mode.value} value={mode.value}>
              {mode.label}
            </option>
          ))}
        </select>
      </div>
    </div>
  );
};
