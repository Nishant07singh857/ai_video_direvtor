'use client';

/**
 * Background section -- har template par (2027-01-01 order).
 * User apni pasand ka background badal sake: rang, gradient
 * (preset + custom), apni photo/video, blurred, transparent --
 * aur khud adjust kar sake (zoom, position, blur, brightness,
 * opacity, dark/light overlay, main photo ka size/position).
 * Live preview CSS se; asal render backend ffmpeg se hota hai.
 */

import { useEffect, useRef, useState } from 'react';
import { ImagePlus } from 'lucide-react';
import type { BackgroundOption } from '@/lib/api';

export interface BackgroundState {
  option: BackgroundOption;
  scope: 'all' | 'slot';
  slot: number;
  file: File | null;
  existingAssetId: string | null;
}

export const DEFAULT_BACKGROUND: BackgroundState = {
  option: {
    type: 'none', color: '#1E6FDB', color2: '#7B2D8B',
    direction: 'vertical', fit: 'fill', scale: 1,
    position_x: 0, position_y: 0, blur: 0, brightness: 0,
    opacity: 1, overlay: 0, fg_scale: 0.86,
    fg_position_x: 0, fg_position_y: 0,
  },
  scope: 'all',
  slot: 0,
  file: null,
  existingAssetId: null,
};

const TYPES = [
  ['none', 'Default'],
  ['solid', 'Rang'],
  ['gradient', 'Gradient'],
  ['media', 'Apna Photo/Video'],
  ['blur', 'Blur'],
  ['transparent', 'Transparent'],
] as const;

const PRESETS: Array<[string, string, string]> = [
  ['sunset', '#FF7E5F', '#FEB47B'],
  ['ocean', '#1E3C72', '#2A5298'],
  ['neela', '#0F2027', '#2C5364'],
  ['hara', '#134E5E', '#71B280'],
  ['gulabi', '#EE9CA7', '#FFDDE1'],
  ['baingani', '#41295A', '#2F0743'],
  ['sunehra', '#F7971E', '#FFD200'],
  ['kaala', '#232526', '#414345'],
  ['laal', '#8E0E00', '#1F1C18'],
  ['aasmaan', '#56CCF2', '#2F80ED'],
];

const SWATCHES = [
  '#111111', '#FFFFFF', '#D92323', '#1E6FDB', '#1E9E4A', '#F5C518',
  '#F28BB4', '#7B2D8B', '#F97316', '#0F766E', '#56CCF2', '#FFF3D6',
];

interface Props {
  value: BackgroundState;
  onChange: (next: BackgroundState) => void;
  aspect: string;
  existingMedia: Array<{ id: string; original_filename: string }>;
}

export function BackgroundPanel({
  value, onChange, aspect, existingMedia,
}: Props) {
  const fileInput = useRef<HTMLInputElement>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const opt = value.option;

  useEffect(() => {
    if (!value.file || !value.file.type.startsWith('image/')) {
      setPreviewUrl(null);
      return undefined;
    }
    const url = URL.createObjectURL(value.file);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [value.file]);

  function set(patch: Partial<BackgroundOption>) {
    onChange({ ...value, option: { ...opt, ...patch } });
  }

  const gradientCss = {
    vertical: `linear-gradient(180deg, ${opt.color}, ${opt.color2})`,
    horizontal: `linear-gradient(90deg, ${opt.color}, ${opt.color2})`,
    diagonal: `linear-gradient(135deg, ${opt.color}, ${opt.color2})`,
    diagonal_up: `linear-gradient(45deg, ${opt.color}, ${opt.color2})`,
  }[opt.direction || 'vertical'];

  const bgStyle: React.CSSProperties =
    opt.type === 'solid' ? { background: opt.color }
      : opt.type === 'gradient' ? { background: gradientCss }
        : opt.type === 'media' && previewUrl
          ? {
            backgroundImage: `url(${previewUrl})`,
            backgroundSize: opt.fit === 'fit' ? 'contain'
              : opt.fit === 'stretch' ? '100% 100%' : 'cover',
            backgroundPosition: `${50 + (opt.position_x || 0) * 50}% `
              + `${50 + (opt.position_y || 0) * 50}%`,
            backgroundRepeat: 'no-repeat',
            backgroundColor: '#000',
          }
          : opt.type === 'transparent'
            ? {
              backgroundImage:
                'repeating-conic-gradient(#3f3f46 0% 25%, #27272a 0% 50%)',
              backgroundSize: '16px 16px',
            }
            : { background: '#27272a' };

  const fgScale = opt.fg_scale ?? 0.86;
  const previewAspect = aspect === '16:9' ? '16 / 9'
    : aspect === '1:1' ? '1 / 1' : '9 / 16';

  return (
    <section aria-label="Background section">
      <h3 className="director-label">
        Background — apni pasand ka (har template par)
      </h3>
      <p className="mb-2 text-[11px] text-neutral-400">
        Rang, gradient, apni photo/video ya blur — jo chaho lagao,
        zoom/position/blur khud adjust karo. Bolkar bhi hoga:
        &ldquo;background neela karo&rdquo;.
      </p>
      <div className="director-tabs flex flex-wrap gap-1" role="group"
        aria-label="Background type">
        {TYPES.map(([t, label]) => (
          <button key={t} type="button" aria-pressed={opt.type === t}
            onClick={() => set({
              type: t,
              blur: t === 'blur' && !opt.blur ? 18 : opt.blur,
            })}>
            {label}
          </button>
        ))}
      </div>

      {opt.type !== 'none' && (
        <div className="mt-2 space-y-3">
          {/* Live preview */}
          <div className="relative mx-auto w-32 overflow-hidden rounded border border-neutral-700"
            style={{ aspectRatio: previewAspect, ...bgStyle }}
            aria-label="Background live preview">
            <div className="absolute flex items-center justify-center rounded bg-neutral-200/90 text-[9px] font-semibold text-neutral-700"
              style={{
                width: `${fgScale * 100}%`,
                height: `${fgScale * 100}%`,
                left: `${(1 - fgScale) * 50
                  + (opt.fg_position_x || 0) * (1 - fgScale) * 50}%`,
                top: `${(1 - fgScale) * 50
                  + (opt.fg_position_y || 0) * (1 - fgScale) * 50}%`,
                filter: opt.type === 'blur' ? 'none' : undefined,
              }}>
              Tumhari photo/video
            </div>
            {(opt.overlay || 0) !== 0 && (
              <div className="pointer-events-none absolute inset-0"
                style={{
                  background: (opt.overlay || 0) < 0 ? '#000' : '#fff',
                  opacity: Math.min(0.9, Math.abs(opt.overlay || 0)),
                }} />
            )}
          </div>
          {opt.type === 'blur' && (
            <p className="text-center text-[10px] text-neutral-400">
              Peeche tumhari hi photo/video blurred lagegi
            </p>
          )}

          {(opt.type === 'solid' || opt.type === 'gradient') && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-1"
                role="group" aria-label="Rang chuno">
                {SWATCHES.map((c) => (
                  <button key={c} type="button" aria-label={`Rang ${c}`}
                    aria-pressed={opt.color === c}
                    className="h-6 w-6 rounded border border-neutral-600"
                    style={{ background: c }}
                    onClick={() => set({ color: c, preset: undefined })} />
                ))}
                <input type="color" aria-label="Apna rang chuno"
                  value={opt.color || '#1E6FDB'}
                  onChange={(e) => set({
                    color: e.target.value.toUpperCase(),
                    preset: undefined,
                  })} />
                <span className="text-[11px]">{opt.color}</span>
              </div>
              {opt.type === 'gradient' && (
                <>
                  <div className="flex flex-wrap gap-1" role="group"
                    aria-label="Gradient preset">
                    {PRESETS.map(([name, c1, c2]) => (
                      <button key={name} type="button"
                        aria-label={`Gradient ${name}`}
                        aria-pressed={opt.preset === name}
                        className="h-6 w-10 rounded border border-neutral-600"
                        style={{
                          background: `linear-gradient(135deg, ${c1}, ${c2})`,
                        }}
                        onClick={() => set({
                          preset: name, color: c1, color2: c2,
                        })} />
                    ))}
                  </div>
                  <label className="flex items-center gap-2 text-[11px]">
                    Dusra rang
                    <input type="color" aria-label="Gradient dusra rang"
                      value={opt.color2 || '#7B2D8B'}
                      onChange={(e) => set({
                        color2: e.target.value.toUpperCase(),
                        preset: undefined,
                      })} />
                    <span>{opt.color2}</span>
                  </label>
                  <div className="director-tabs flex flex-wrap gap-1"
                    role="group" aria-label="Gradient direction">
                    {([['vertical', 'Upar-Neeche'],
                      ['horizontal', 'Left-Right'],
                      ['diagonal', 'Diagonal'],
                      ['diagonal_up', 'Diagonal Ulta']] as const)
                      .map(([d, label]) => (
                        <button key={d} type="button"
                          aria-pressed={opt.direction === d}
                          onClick={() => set({ direction: d })}>
                          {label}
                        </button>
                      ))}
                  </div>
                </>
              )}
            </div>
          )}

          {opt.type === 'media' && (
            <div className="space-y-2">
              <button type="button" className="director-btn w-full"
                onClick={() => fileInput.current?.click()}>
                <ImagePlus size={14} /> Apna background photo/video daalo
              </button>
              <input ref={fileInput} type="file" className="hidden"
                aria-label="Background photo ya video upload karo"
                accept="image/*,video/*"
                onChange={(e) => {
                  const f = e.target.files?.[0] || null;
                  onChange({ ...value, file: f, existingAssetId: null });
                  e.target.value = '';
                }} />
              {value.file && (
                <p className="text-[11px]">
                  Background: {value.file.name}{' '}
                  <button type="button" className="text-rose-300"
                    aria-label="Background file hatao"
                    onClick={() => onChange({ ...value, file: null })}>
                    ✕
                  </button>
                </p>
              )}
              {existingMedia.length > 0 && (
                <label className="block text-[11px]">
                  Ya pehle upload kiya hua chuno:
                  <select className="director-input mt-1 w-full"
                    aria-label="Pehle upload kiya background chuno"
                    value={value.existingAssetId || ''}
                    onChange={(e) => onChange({
                      ...value,
                      existingAssetId: e.target.value || null,
                      file: null,
                    })}>
                    <option value="">— chuno —</option>
                    {existingMedia.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.original_filename}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <div className="director-tabs flex gap-1" role="group"
                aria-label="Background fit">
                {([['fill', 'Poora Bharo'], ['fit', 'Poora Dikhao'],
                  ['stretch', 'Kheencho']] as const).map(([f, label]) => (
                  <button key={f} type="button"
                    aria-pressed={opt.fit === f}
                    onClick={() => set({ fit: f })}>
                    {label}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Adjust sliders */}
          <div className="space-y-1.5">
            {(opt.type === 'media' || opt.type === 'blur') && (
              <>
                <Slider label="Background zoom" min={0.25} max={4}
                  step={0.05} value={opt.scale ?? 1}
                  onChange={(v) => set({ scale: v })} />
                <Slider label="Background left-right" min={-1} max={1}
                  step={0.05} value={opt.position_x ?? 0}
                  onChange={(v) => set({ position_x: v })} />
                <Slider label="Background upar-neeche" min={-1} max={1}
                  step={0.05} value={opt.position_y ?? 0}
                  onChange={(v) => set({ position_y: v })} />
              </>
            )}
            <Slider label="Blur" min={0} max={50} step={1}
              value={opt.blur ?? 0}
              onChange={(v) => set({ blur: v })} />
            <Slider label="Brightness" min={-1} max={1} step={0.05}
              value={opt.brightness ?? 0}
              onChange={(v) => set({ brightness: v })} />
            <Slider label="Opacity (kitna dikhe)" min={0} max={1}
              step={0.05} value={opt.opacity ?? 1}
              onChange={(v) => set({ opacity: v })} />
            <Slider label="Dark / Light overlay" min={-1} max={1}
              step={0.05} value={opt.overlay ?? 0}
              onChange={(v) => set({ overlay: v })} />
            <Slider label="Main photo/video size" min={0.2} max={1}
              step={0.02} value={fgScale}
              onChange={(v) => set({ fg_scale: v })} />
            <Slider label="Main photo left-right" min={-1} max={1}
              step={0.05} value={opt.fg_position_x ?? 0}
              onChange={(v) => set({ fg_position_x: v })} />
            <Slider label="Main photo upar-neeche" min={-1} max={1}
              step={0.05} value={opt.fg_position_y ?? 0}
              onChange={(v) => set({ fg_position_y: v })} />
          </div>

          <div className="flex items-center gap-2 text-[11px]">
            <span>Lagao:</span>
            <div className="director-tabs flex gap-1" role="group"
              aria-label="Background kahan lage">
              <button type="button" aria-pressed={value.scope === 'all'}
                onClick={() => onChange({ ...value, scope: 'all' })}>
                Poori video
              </button>
              <button type="button" aria-pressed={value.scope === 'slot'}
                onClick={() => onChange({ ...value, scope: 'slot' })}>
                Ek slot
              </button>
            </div>
            {value.scope === 'slot' && (
              <label className="flex items-center gap-1">
                Slot number
                <input type="number" min={0} max={50}
                  className="director-input w-16"
                  aria-label="Background slot number"
                  value={value.slot}
                  onChange={(e) => onChange({
                    ...value,
                    slot: Math.max(0, Number(e.target.value) || 0),
                  })} />
              </label>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

function Slider({ label, min, max, step, value, onChange }: {
  label: string; min: number; max: number; step: number;
  value: number; onChange: (v: number) => void;
}) {
  return (
    <label className="flex items-center gap-2 text-[11px]">
      <span className="w-36 shrink-0">{label}</span>
      <input type="range" className="min-w-0 flex-1"
        aria-label={label} min={min} max={max} step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))} />
      <span className="w-10 text-right tabular-nums">
        {Number(value).toFixed(step < 1 ? 2 : 0)}
      </span>
    </label>
  );
}
