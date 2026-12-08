'use client';

import React, { useState, useCallback } from 'react';
import { colorWheelsApi, WheelRGB } from '@/lib/api';

export interface ColorWheelsState {
  lift: WheelRGB;
  gamma: WheelRGB;
  gain: WheelRGB;
}

export interface ColorWheelsProps {
  activeTimelineId?: string;
  exposure?: number;
  contrast?: number;
  saturation?: number;
  initialValue?: Partial<ColorWheelsState>;
  onChange?: (state: ColorWheelsState, ffmpegFilter?: string) => void;
}

const ZERO_WHEEL: WheelRGB = { r: 0, g: 0, b: 0 };

const clampWheel = (v: number): number => Math.max(-1, Math.min(1, Number(v.toFixed(3))));

type WheelKey = 'lift' | 'gamma' | 'gain';

const WHEEL_META: { key: WheelKey; label: string; tone: string }[] = [
  { key: 'lift', label: 'Shadows (Lift)', tone: 'text-sky-300' },
  { key: 'gamma', label: 'Midtones (Gamma)', tone: 'text-amber-300' },
  { key: 'gain', label: 'Highlights (Gain)', tone: 'text-rose-300' },
];

export const ColorWheels: React.FC<ColorWheelsProps> = ({
  exposure = 0,
  contrast = 0,
  saturation = 1,
  initialValue,
  onChange,
}) => {
  const [wheels, setWheels] = useState<ColorWheelsState>({
    lift: initialValue?.lift ? { ...initialValue.lift } : { ...ZERO_WHEEL },
    gamma: initialValue?.gamma ? { ...initialValue.gamma } : { ...ZERO_WHEEL },
    gain: initialValue?.gain ? { ...initialValue.gain } : { ...ZERO_WHEEL },
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filterPreview, setFilterPreview] = useState<string | null>(null);
  const [draggingWheel, setDraggingWheel] = useState<WheelKey | null>(null);

  const updateChannel = useCallback(
    (wheelKey: WheelKey, channel: keyof WheelRGB, value: number) => {
      setWheels((prev) => ({
        ...prev,
        [wheelKey]: {
          ...prev[wheelKey],
          [channel]: clampWheel(value),
        },
      }));
    },
    []
  );

  const handlePadPointer = useCallback(
    (wheelKey: WheelKey, e: React.PointerEvent<HTMLDivElement>) => {
      const rect = e.currentTarget.getBoundingClientRect();
      const nx = Math.max(-1, Math.min(1, ((e.clientX - rect.left) / rect.width) * 2 - 1));
      const ny = Math.max(-1, Math.min(1, -(((e.clientY - rect.top) / rect.height) * 2 - 1)));
      // Map 2D color wheel coordinates onto balanced R/G/B offsets (zero-sum hue shift)
      const r = clampWheel(nx * 0.6);
      const b = clampWheel(-nx * 0.3 + ny * 0.5);
      const g = clampWheel(-nx * 0.3 - ny * 0.5);
      setWheels((prev) => ({
        ...prev,
        [wheelKey]: { r, g, b },
      }));
    },
    []
  );

  const handleApplyGrade = async () => {
    setSaving(true);
    setError(null);
    try {
      // Map Lumetri slider contrast (-100..100) into color_wheels contrast scale (0.1..3.0)
      const normalizedContrast = Math.max(0.1, Math.min(3.0, 1.0 + contrast / 100));
      const res = await colorWheelsApi.fullGrade({
        lift: wheels.lift,
        gamma: wheels.gamma,
        gain: wheels.gain,
        exposure: Math.max(-5, Math.min(5, exposure)),
        contrast: normalizedContrast,
        saturation: Math.max(0, Math.min(3, saturation)),
      });
      const filt = res.data?.ffmpeg_filter || '';
      setFilterPreview(filt);
      onChange?.(wheels, filt);
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Failed to compute color grade');
    } finally {
      setSaving(false);
    }
  };

  const handleReset = () => {
    const resetState: ColorWheelsState = {
      lift: { ...ZERO_WHEEL },
      gamma: { ...ZERO_WHEEL },
      gain: { ...ZERO_WHEEL },
    };
    setWheels(resetState);
    setFilterPreview(null);
    setError(null);
    onChange?.(resetState);
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-white">Color Wheels</h3>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleReset}
            className="px-2 py-1 text-[11px] rounded border border-gray-700 text-gray-300 hover:bg-gray-800"
          >
            Reset
          </button>
          <button
            type="button"
            onClick={() => void handleApplyGrade()}
            disabled={saving}
            className="px-2.5 py-1 text-[11px] font-medium rounded bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50"
          >
            {saving ? 'Applying...' : 'Apply Grade'}
          </button>
        </div>
      </div>

      {error && (
        <div className="p-2 rounded bg-rose-950/60 border border-rose-700/60 text-rose-300 text-xs">
          {error}
        </div>
      )}

      {filterPreview && (
        <div className="p-2 rounded bg-gray-950 border border-gray-800 text-[10px] font-mono text-emerald-300 break-all">
          Filter: {filterPreview}
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        {WHEEL_META.map(({ key, label, tone }) => {
          const w = wheels[key];
          // Inverse visual dot projection from R/G/B offsets
          const dotX = Math.max(-1, Math.min(1, w.r - (w.g + w.b) * 0.5));
          const dotY = Math.max(-1, Math.min(1, w.b - w.g));

          return (
            <div key={key} className="bg-gray-800/80 border border-gray-700 rounded-lg p-3 flex flex-col items-center gap-2">
              <span className={`text-xs font-medium ${tone}`}>{label}</span>

              <div
                role="slider"
                aria-label={`${label} color wheel`}
                aria-valuemin={-1}
                aria-valuemax={1}
                aria-valuenow={Number(w.r.toFixed(2))}
                aria-valuetext={`R:${w.r.toFixed(2)} G:${w.g.toFixed(2)} B:${w.b.toFixed(2)}`}
                onPointerDown={(e) => {
                  setDraggingWheel(key);
                  e.currentTarget.setPointerCapture?.(e.pointerId);
                  handlePadPointer(key, e);
                }}
                onPointerMove={(e) => {
                  if (draggingWheel === key) {
                    handlePadPointer(key, e);
                  }
                }}
                onPointerUp={() => setDraggingWheel(null)}
                onPointerCancel={() => setDraggingWheel(null)}
                className="relative w-24 h-24 rounded-full border-2 border-gray-600 cursor-crosshair select-none touch-none"
                style={{
                  background:
                    'conic-gradient(from 0deg, #ef4444, #eab308, #22c55e, #06b6d4, #3b82f6, #a855f7, #ef4444)',
                  boxShadow: 'inset 0 0 22px rgba(17, 24, 39, 0.72)',
                }}
              >
                <div className="absolute inset-0 rounded-full bg-radial from-white/75 via-transparent to-transparent pointer-events-none" />
                <div
                  className="absolute w-3 h-3 rounded-full bg-white border-2 border-gray-900 shadow pointer-events-none -translate-x-1/2 -translate-y-1/2"
                  style={{
                    left: `${50 + dotX * 42}%`,
                    top: `${50 - dotY * 42}%`,
                  }}
                />
              </div>

              <div className="w-full space-y-1 text-[10px]">
                {(['r', 'g', 'b'] as (keyof WheelRGB)[]).map((ch) => (
                  <label key={ch} className="flex items-center gap-1.5 text-gray-400">
                    <span className="w-3 uppercase font-mono">{ch}</span>
                    <input
                      type="range"
                      aria-label={`${label} ${ch.toUpperCase()}`}
                      min={-1}
                      max={1}
                      step={0.02}
                      value={w[ch]}
                      onChange={(e) => updateChannel(key, ch, parseFloat(e.target.value))}
                      className="flex-1 h-1 bg-gray-700 rounded cursor-pointer accent-blue-500"
                    />
                    <span className="w-9 text-right font-mono text-gray-300">
                      {w[ch].toFixed(2)}
                    </span>
                  </label>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
