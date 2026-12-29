import React, { useState } from 'react';
import { imageEditingApi } from '@/lib/api';

type PanDirection =
  | 'none'
  | 'left'
  | 'right'
  | 'up'
  | 'down'
  | 'top-left'
  | 'top-right'
  | 'bottom-left'
  | 'bottom-right';

interface KenBurnsState {
  startZoom: number;
  endZoom: number;
  panDirection: PanDirection;
}

interface ImagePropertiesProps {
  timelineId?: string;
  mediaId?: string;
  selectedClipId?: string;
  isImage?: boolean;
  initialState?: Partial<KenBurnsState>;
  onChange?: (state: KenBurnsState) => void;
  onMediaRefresh?: () => void;
}

const PAN_OPTIONS: { value: PanDirection; label: string }[] = [
  { value: 'none', label: 'None' },
  { value: 'left', label: 'Left' },
  { value: 'right', label: 'Right' },
  { value: 'up', label: 'Up' },
  { value: 'down', label: 'Down' },
  { value: 'top-left', label: 'Top-Left' },
  { value: 'top-right', label: 'Top-Right' },
  { value: 'bottom-left', label: 'Bottom-Left' },
  { value: 'bottom-right', label: 'Bottom-Right' },
];

export const ImageProperties: React.FC<ImagePropertiesProps> = ({
  timelineId,
  mediaId,
  selectedClipId,
  initialState,
  onChange,
  onMediaRefresh,
}) => {
  const [state, setState] = useState<KenBurnsState>({
    startZoom: initialState?.startZoom ?? 100,
    endZoom: initialState?.endZoom ?? 120,
    panDirection: initialState?.panDirection ?? 'none',
  });
  const [duration, setDuration] = useState(5.0);
  const [brightness, setBrightness] = useState(1.0);
  const [contrast, setContrast] = useState(1.0);
  const [saturation, setSaturation] = useState(1.0);
  const [blur, setBlur] = useState(0);
  const [rotate, setRotate] = useState(0);
  const [preset, setPreset] = useState('none');
  const [statusMsg, setStatusMsg] = useState('');
  const [busy, setBusy] = useState(false);

  const update = (key: keyof KenBurnsState, value: number | PanDirection) => {
    const next = { ...state, [key]: value };
    setState(next);
    onChange?.(next);
  };

  const saveKenBurns = async () => {
    if (!timelineId || !mediaId || !selectedClipId) {
      setStatusMsg('Timeline par image clip select karo pehle — bina clip ke Ken Burns save nahi hoga.');
      return;
    }
    setBusy(true);
    setStatusMsg('');
    try {
      await imageEditingApi.upsertKenBurns({
        timeline_id: timelineId,
        media_asset_id: mediaId,
        track_item_id: selectedClipId,
        duration,
        start_zoom: state.startZoom,
        end_zoom: state.endZoom,
        pan_direction: state.panDirection,
      });
      setStatusMsg('Ken Burns animation saved to timeline.');
    } catch (err: any) {
      setStatusMsg(err?.response?.data?.detail || 'Failed to save Ken Burns.');
    } finally {
      setBusy(false);
    }
  };

  const applyImageEdits = async () => {
    if (!mediaId) {
      setStatusMsg('Select an image asset from the bin first.');
      return;
    }
    setBusy(true);
    setStatusMsg('');
    try {
      const res = await imageEditingApi.adjust({
        media_id: mediaId,
        brightness,
        contrast,
        saturation,
        blur,
        rotate,
        preset,
      });
      setStatusMsg(`Saved edited image (${res.width}x${res.height}).`);
      onMediaRefresh?.();
    } catch (err: any) {
      setStatusMsg(err?.response?.data?.detail || 'Image adjustment failed (select a valid still image).');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col bg-gray-900 text-gray-200 p-3 space-y-4 rounded border border-gray-800">
      <div className="text-xs font-semibold tracking-wider text-gray-400 uppercase">Ken Burns Animation</div>

      <div className="space-y-1">
        <div className="flex justify-between text-xs">
          <label className="text-gray-400">Start Zoom</label>
          <span>{state.startZoom}%</span>
        </div>
        <input aria-label="Start Zoom"
          type="range"
          min="50"
          max="200"
          className="w-full accent-blue-500"
          value={state.startZoom}
          onChange={(e) => update('startZoom', Number(e.target.value))}
        />
      </div>

      <div className="space-y-1">
        <div className="flex justify-between text-xs">
          <label className="text-gray-400">End Zoom</label>
          <span>{state.endZoom}%</span>
        </div>
        <input aria-label="End Zoom"
          type="range"
          min="50"
          max="200"
          className="w-full accent-blue-500"
          value={state.endZoom}
          onChange={(e) => update('endZoom', Number(e.target.value))}
        />
      </div>

      <div className="grid grid-cols-2 gap-2">
        <div>
          <label className="text-[11px] text-gray-400">Pan</label>
          <select aria-label="Pan"
            className="w-full bg-gray-800 text-xs rounded p-1.5 mt-1"
            value={state.panDirection}
            onChange={(e) => update('panDirection', e.target.value as PanDirection)}
          >
            {PAN_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </select>
        </div>
        <div>
          <label className="text-[11px] text-gray-400">Duration (s)</label>
          <input aria-label="Duration"
            type="number"
            min={0.5}
            step={0.5}
            value={duration}
            onChange={(e) => setDuration(Number(e.target.value) || 5)}
            className="w-full bg-gray-800 text-xs rounded p-1.5 mt-1"
          />
        </div>
      </div>

      <button
        onClick={() => void saveKenBurns()}
        disabled={busy || !timelineId || !mediaId}
        className="w-full bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-xs font-medium py-1.5 rounded"
      >
        Save Ken Burns Keyframe
      </button>

      <div className="border-t border-gray-800 pt-3 space-y-2">
        <div className="text-xs font-semibold tracking-wider text-gray-400 uppercase">Still Image Grading</div>
        <div className="grid grid-cols-2 gap-2 text-xs">
          <label className="block">
            <span className="text-gray-400">Brightness ({brightness.toFixed(1)})</span>
            <input type="range" min="0.2" max="2.0" step="0.1" value={brightness} onChange={(e) => setBrightness(Number(e.target.value))} className="w-full" />
          </label>
          <label className="block">
            <span className="text-gray-400">Contrast ({contrast.toFixed(1)})</span>
            <input type="range" min="0.2" max="2.0" step="0.1" value={contrast} onChange={(e) => setContrast(Number(e.target.value))} className="w-full" />
          </label>
          <label className="block">
            <span className="text-gray-400">Saturation ({saturation.toFixed(1)})</span>
            <input type="range" min="0.0" max="2.5" step="0.1" value={saturation} onChange={(e) => setSaturation(Number(e.target.value))} className="w-full" />
          </label>
          <label className="block">
            <span className="text-gray-400">Blur ({blur}px)</span>
            <input type="range" min="0" max="15" step="1" value={blur} onChange={(e) => setBlur(Number(e.target.value))} className="w-full" />
          </label>
        </div>

        <div className="grid grid-cols-2 gap-2 text-xs">
          <select aria-label="Image preset" value={preset} onChange={(e) => setPreset(e.target.value)} className="bg-gray-800 rounded p-1.5">
            <option value="none">No Preset</option>
            <option value="grayscale">Grayscale</option>
            <option value="sepia">Sepia</option>
            <option value="vivid">Vivid</option>
            <option value="warm">Warm</option>
            <option value="cool">Cool</option>
          </select>
          <select aria-label="Rotate image" value={rotate} onChange={(e) => setRotate(Number(e.target.value))} className="bg-gray-800 rounded p-1.5">
            <option value={0}>Rotate 0°</option>
            <option value={90}>Rotate 90°</option>
            <option value={180}>Rotate 180°</option>
            <option value={270}>Rotate 270°</option>
          </select>
        </div>

        <button
          onClick={() => void applyImageEdits()}
          disabled={busy || !mediaId}
          className="w-full bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-medium py-1.5 rounded"
        >
          Apply & Save Edited Image
        </button>
      </div>

      {statusMsg && <p className="text-[11px] text-emerald-300">{statusMsg}</p>}
    </div>
  );
};
