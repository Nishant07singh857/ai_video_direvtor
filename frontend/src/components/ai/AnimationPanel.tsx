'use client';

/**
 * Animation section -- default ON (2027-01-01 order: video
 * sad/static lag rahi thi). Photo entrance, photo motion,
 * text animation, background FX aur scene transition --
 * style preset (Mazedaar/Professional/Shaant) + speed +
 * intensity, har cheez Auto par chhod sakte ho ya khud chuno.
 * Live preview CSS keyframes se; asal render backend karta hai.
 */

import type { AnimationConfig } from '@/lib/api';

export const DEFAULT_ANIMATION: AnimationConfig = {
  enabled: true,
  style: 'mazedaar',
  speed: 1,
  intensity: 1,
  entrance: 'auto',
  photo_motion: 'auto',
  text_animation: 'auto',
  background_fx: 'auto',
  transition_style: 'auto',
};

const STYLES = [
  ['mazedaar', 'Mazedaar', 'Bounce, pop, confetti — reel/shorts ke liye'],
  ['professional', 'Professional', 'Saaf slide/fade — business/ads ke liye'],
  ['shaant', 'Shaant', 'Dheere fade/zoom — shaant, classy feel'],
] as const;

const ENTRANCES = [
  ['auto', 'Auto (style se)'],
  ['pop', 'Pop (phat se bada)'],
  ['bounce', 'Bounce (uchhal kar)'],
  ['slide_up', 'Slide Up (neeche se)'],
  ['slide_left', 'Slide Left (baayein se)'],
  ['slide_right', 'Slide Right (daayein se)'],
  ['flip', 'Flip (palat kar)'],
  ['fade_zoom', 'Fade Zoom (dheere bada)'],
  ['none', 'Koi nahi'],
] as const;

const PHOTO_MOTIONS = [
  ['auto', 'Auto (style se)'],
  ['zoom_in', 'Zoom In (paas aaye)'],
  ['zoom_out', 'Zoom Out (door jaye)'],
  ['pan_left', 'Pan Left'],
  ['pan_right', 'Pan Right'],
  ['pan_up', 'Pan Up'],
  ['pan_down', 'Pan Down'],
  ['none', 'Koi nahi (photo ruki rahe)'],
] as const;

const TEXT_ANIMATIONS = [
  ['auto', 'Auto (style se)'],
  ['pop', 'Pop'],
  ['bounce', 'Bounce'],
  ['slide_up', 'Slide Up'],
  ['typewriter', 'Typewriter (ek-ek akshar)'],
  ['word_by_word', 'Word by Word (shabd-shabd)'],
  ['glow', 'Glow (chamak)'],
  ['fade', 'Fade'],
  ['none', 'Koi nahi'],
] as const;

const BACKGROUND_FX = [
  ['auto', 'Auto (style se)'],
  ['confetti', 'Confetti'],
  ['stars', 'Stars (taare chamke)'],
  ['shapes', 'Shapes (aakaar ghume)'],
  ['pulse', 'Pulse (dhadkan)'],
  ['gradient_shift', 'Gradient Shift (rang badle)'],
  ['none', 'Koi nahi'],
] as const;

const TRANSITIONS = [
  ['auto', 'Auto (style se)'],
  ['zoom_punch', 'Zoom Punch'],
  ['whip_pan', 'Whip Pan (tez ghumav)'],
  ['cube_flip', 'Cube Flip'],
  ['page_turn', 'Page Turn (panna palte)'],
  ['fade', 'Fade'],
  ['none', 'Koi nahi (seedha cut)'],
] as const;

// Auto ka matlab preview me style ka default dikhao.
const STYLE_DEFAULTS = {
  mazedaar: {
    entrance: 'bounce', photo_motion: 'zoom_in',
    text_animation: 'pop', background_fx: 'confetti',
    bg: 'linear-gradient(160deg, #7B2D8B, #D92323 55%, #F97316)',
  },
  professional: {
    entrance: 'slide_up', photo_motion: 'pan_right',
    text_animation: 'slide_up', background_fx: 'shapes',
    bg: 'linear-gradient(160deg, #0F2027, #1E6FDB)',
  },
  shaant: {
    entrance: 'fade_zoom', photo_motion: 'zoom_out',
    text_animation: 'fade', background_fx: 'stars',
    bg: 'linear-gradient(160deg, #134E5E, #71B280)',
  },
} as const;

const PARTICLES = Array.from({ length: 14 }, (_, i) => ({
  left: (i * 37 + 11) % 92,
  delay: (i % 7) * 0.35,
  size: 4 + (i % 3) * 2,
  color: ['#F5C518', '#56CCF2', '#F28BB4', '#7CFC9A'][i % 4],
}));

interface Props {
  value: AnimationConfig;
  onChange: (next: AnimationConfig) => void;
  aspect: string;
}

export function AnimationPanel({ value, onChange, aspect }: Props) {
  const set = (patch: Partial<AnimationConfig>) =>
    onChange({ ...value, ...patch });
  const defaults = STYLE_DEFAULTS[value.style];
  const entrance = value.entrance === 'auto'
    ? defaults.entrance : value.entrance;
  const photoMotion = value.photo_motion === 'auto'
    ? defaults.photo_motion : value.photo_motion;
  const textAnim = value.text_animation === 'auto'
    ? defaults.text_animation : value.text_animation;
  const bgFx = value.background_fx === 'auto'
    ? defaults.background_fx : value.background_fx;
  const previewAspect = aspect === '16:9' ? '16 / 9'
    : aspect === '1:1' ? '1 / 1' : '9 / 16';
  const dur = 2.4 / Math.max(0.25, value.speed);
  const amp = Math.max(0, value.intensity);

  return (
    <section aria-label="Animation section">
      <style>{PREVIEW_CSS}</style>
      <h3 className="director-label">
        Animation (video jeevant lagegi)
      </h3>
      <p className="mb-2 text-[11px] text-neutral-400">
        Photo uchhal kar aayegi, text pop karega, peeche effects
        chalenge — video static/sad nahi lagegi. Default ON hai.
      </p>

      <div className="director-tabs flex gap-1" role="group"
        aria-label="Animation on ya off">
        <button type="button" aria-pressed={value.enabled}
          onClick={() => set({ enabled: true })}>
          ON — jeevant
        </button>
        <button type="button" aria-pressed={!value.enabled}
          onClick={() => set({ enabled: false })}>
          OFF — static
        </button>
      </div>

      {/* Live preview: style/entrance/speed/intensity badalte hi
          key badal jati hai, animation phir se chalti hai. */}
      <div className="relative mx-auto mt-2 w-32 overflow-hidden rounded border border-neutral-700"
        style={{
          aspectRatio: previewAspect,
          background: value.enabled ? defaults.bg : '#27272a',
        }}
        aria-label="Animation live preview">
        {value.enabled && (
          <div key={JSON.stringify(value)} className="absolute inset-0"
            style={{ ['--anim-amp' as string]: amp }}>
            {bgFx === 'confetti' && PARTICLES.map((p, i) => (
              <span key={i} className="anim-fx-confetti"
                style={{
                  left: `${p.left}%`, width: p.size, height: p.size * 0.5,
                  background: p.color, animationDelay: `${p.delay}s`,
                  animationDuration: `${dur * 1.4}s`,
                }} />
            ))}
            {bgFx === 'stars' && PARTICLES.map((p, i) => (
              <span key={i} className="anim-fx-star"
                style={{
                  left: `${p.left}%`, top: `${(i * 23 + 7) % 85}%`,
                  fontSize: p.size + 4, animationDelay: `${p.delay}s`,
                  animationDuration: `${dur}s`,
                }}>✦</span>
            ))}
            {bgFx === 'shapes' && PARTICLES.slice(0, 6).map((p, i) => (
              <span key={i} className="anim-fx-shape"
                style={{
                  left: `${p.left}%`, top: `${(i * 29 + 9) % 80}%`,
                  width: p.size + 6, height: p.size + 6,
                  borderColor: p.color, animationDelay: `${p.delay}s`,
                  animationDuration: `${dur * 2}s`,
                }} />
            ))}
            {bgFx === 'pulse' && <span className="anim-fx-pulse"
              style={{ animationDuration: `${dur}s` }} />}
            {bgFx === 'gradient_shift' && (
              <span className="anim-fx-gradient"
                style={{ animationDuration: `${dur * 2}s` }} />
            )}
            <div className={`anim-enter-${entrance} absolute inset-x-3 top-[16%]`}
              style={{ animationDuration: `${dur}s` }}>
              <div className={`anim-motion-${photoMotion} flex aspect-square items-center justify-center rounded bg-neutral-200/95 text-center text-[9px] font-semibold text-neutral-700`}
                style={{ animationDuration: `${dur * 1.6}s` }}>
                Tumhari<br />photo/video
              </div>
            </div>
            <div className="absolute inset-x-1 bottom-[10%] text-center">
              {textAnim === 'word_by_word' ? (
                <span className="text-[13px] font-extrabold text-white"
                  style={{ textShadow: '0 1px 4px #000a' }}>
                  {['Dhamaka', 'offer', 'aa', 'gaya!'].map((w, i) => (
                    <span key={i} className="anim-text-word"
                      style={{
                        animationDelay: `${(i * dur) / 6}s`,
                        animationDuration: `${dur}s`,
                      }}>{w}{' '}</span>
                  ))}
                </span>
              ) : (
                <span className={`anim-text-${textAnim} inline-block text-[13px] font-extrabold text-white`}
                  style={{
                    textShadow: '0 1px 4px #000a',
                    animationDuration: `${dur}s`,
                  }}>
                  Dhamaka offer!
                </span>
              )}
            </div>
          </div>
        )}
        {!value.enabled && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 p-2 text-center">
            <div className="flex aspect-square w-3/5 items-center justify-center rounded bg-neutral-400 text-[9px] font-semibold text-neutral-700">
              Tumhari photo
            </div>
            <span className="text-[11px] font-bold text-neutral-400">
              Dhamaka offer!
            </span>
            <span className="text-[9px] text-neutral-500">
              OFF — kuch nahi hilega
            </span>
          </div>
        )}
      </div>

      {value.enabled && (
        <div className="mt-2 space-y-3">
          <div>
            <div className="director-tabs flex gap-1" role="group"
              aria-label="Animation style">
              {STYLES.map(([s, label]) => (
                <button key={s} type="button"
                  aria-pressed={value.style === s}
                  onClick={() => set({ style: s })}>
                  {label}
                </button>
              ))}
            </div>
            <p className="mt-1 text-[10px] text-neutral-400">
              {STYLES.find(([s]) => s === value.style)?.[2]}
            </p>
          </div>

          <div className="space-y-1.5">
            <Slider label="Tez-Dheere (speed)" min={0.25} max={3}
              step={0.25} value={value.speed} suffix="x"
              onChange={(v) => set({ speed: v })} />
            <Slider label="Kitna zor (intensity)" min={0} max={2}
              step={0.1} value={value.intensity} suffix="x"
              onChange={(v) => set({ intensity: v })} />
          </div>

          <div className="grid grid-cols-1 gap-2">
            <AnimSelect label="Photo kaise aaye (entrance)"
              options={ENTRANCES} value={value.entrance}
              onChange={(v) => set({
                entrance: v as AnimationConfig['entrance'],
              })} />
            <AnimSelect label="Photo hilti rahe (photo motion)"
              options={PHOTO_MOTIONS} value={value.photo_motion}
              onChange={(v) => set({
                photo_motion: v as AnimationConfig['photo_motion'],
              })} />
            <AnimSelect label="Text animation"
              options={TEXT_ANIMATIONS} value={value.text_animation}
              onChange={(v) => set({
                text_animation: v as AnimationConfig['text_animation'],
              })} />
            <AnimSelect label="Peeche ke effects (background FX)"
              options={BACKGROUND_FX} value={value.background_fx}
              onChange={(v) => set({
                background_fx: v as AnimationConfig['background_fx'],
              })} />
            <AnimSelect label="Scene badlav (transition)"
              options={TRANSITIONS} value={value.transition_style}
              onChange={(v) => set({
                transition_style:
                  v as AnimationConfig['transition_style'],
              })} />
          </div>
          <p className="text-[10px] text-neutral-400">
            Sab Auto par rakho to style ke hisaab se khud best
            animation lagegi; chaaho to har cheez alag chuno.
          </p>
        </div>
      )}
    </section>
  );
}

function AnimSelect({ label, options, value, onChange }: {
  label: string;
  options: ReadonlyArray<readonly [string, string]>;
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <label className="block text-[11px]">
      {label}
      <select className="director-input mt-1 w-full"
        aria-label={label} value={value}
        onChange={(e) => onChange(e.target.value)}>
        {options.map(([v, text]) => (
          <option key={v} value={v}>{text}</option>
        ))}
      </select>
    </label>
  );
}

function Slider({ label, min, max, step, value, suffix, onChange }: {
  label: string; min: number; max: number; step: number;
  value: number; suffix: string; onChange: (v: number) => void;
}) {
  return (
    <label className="flex items-center gap-2 text-[11px]">
      <span className="w-36 shrink-0">{label}</span>
      <input type="range" className="min-w-0 flex-1"
        aria-label={label} min={min} max={max} step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))} />
      <span className="w-10 text-right tabular-nums">
        {Number(value).toFixed(2).replace(/0$/, '')}{suffix}
      </span>
    </label>
  );
}

// Preview keyframes: entrance/text ek baar aakar rukte hain phir
// loop (55% ke baad hold), photo motion dheere-dheere aage-peeche.
// --anim-amp intensity hai: 0 = lagbhag sthir, 2 = dugna zor.
const PREVIEW_CSS = `
@keyframes anim-pop { 0%{transform:scale(calc(1 - .7*var(--anim-amp,1)));opacity:0}
  35%{transform:scale(calc(1 + .18*var(--anim-amp,1)));opacity:1}
  50%,100%{transform:scale(1);opacity:1} }
@keyframes anim-bounce { 0%{transform:translateY(calc(-46px*var(--anim-amp,1)));opacity:0}
  30%{transform:translateY(0);opacity:1}
  42%{transform:translateY(calc(-14px*var(--anim-amp,1)))}
  54%{transform:translateY(0)}
  63%{transform:translateY(calc(-6px*var(--anim-amp,1)))}
  72%,100%{transform:translateY(0);opacity:1} }
@keyframes anim-slide-up { 0%{transform:translateY(calc(42px*var(--anim-amp,1)));opacity:0}
  45%,100%{transform:translateY(0);opacity:1} }
@keyframes anim-slide-left { 0%{transform:translateX(calc(-64px*var(--anim-amp,1)));opacity:0}
  45%,100%{transform:translateX(0);opacity:1} }
@keyframes anim-slide-right { 0%{transform:translateX(calc(64px*var(--anim-amp,1)));opacity:0}
  45%,100%{transform:translateX(0);opacity:1} }
@keyframes anim-flip { 0%{transform:perspective(320px) rotateY(calc(90deg*var(--anim-amp,1)));opacity:0}
  45%,100%{transform:perspective(320px) rotateY(0);opacity:1} }
@keyframes anim-fade-zoom { 0%{transform:scale(calc(1 - .25*var(--anim-amp,1)));opacity:0}
  55%,100%{transform:scale(1);opacity:1} }
@keyframes anim-fade { 0%{opacity:0} 50%,100%{opacity:1} }
@keyframes anim-glow { 0%,100%{text-shadow:0 1px 4px #000a}
  50%{text-shadow:0 0 calc(14px*var(--anim-amp,1)) #F5C518,0 1px 4px #000a} }
@keyframes anim-typewriter { 0%{width:0} 55%,100%{width:100%} }
@keyframes anim-word { 0%{opacity:0;transform:translateY(6px)}
  25%,100%{opacity:1;transform:translateY(0)} }
@keyframes anim-zoom-in { from{transform:scale(1)}
  to{transform:scale(calc(1 + .14*var(--anim-amp,1)))} }
@keyframes anim-zoom-out { from{transform:scale(calc(1 + .14*var(--anim-amp,1)))}
  to{transform:scale(1)} }
@keyframes anim-pan-left { from{transform:translateX(calc(7px*var(--anim-amp,1)))}
  to{transform:translateX(calc(-7px*var(--anim-amp,1)))} }
@keyframes anim-pan-right { from{transform:translateX(calc(-7px*var(--anim-amp,1)))}
  to{transform:translateX(calc(7px*var(--anim-amp,1)))} }
@keyframes anim-pan-up { from{transform:translateY(calc(7px*var(--anim-amp,1)))}
  to{transform:translateY(calc(-7px*var(--anim-amp,1)))} }
@keyframes anim-pan-down { from{transform:translateY(calc(-7px*var(--anim-amp,1)))}
  to{transform:translateY(calc(7px*var(--anim-amp,1)))} }
@keyframes anim-confetti-fall { 0%{transform:translateY(-8px) rotate(0);opacity:1}
  100%{transform:translateY(190px) rotate(540deg);opacity:.15} }
@keyframes anim-star-twinkle { 0%,100%{opacity:.15;transform:scale(.7)}
  50%{opacity:1;transform:scale(1.25)} }
@keyframes anim-shape-spin { from{transform:rotate(0)} to{transform:rotate(360deg)} }
@keyframes anim-pulse-ring { 0%{transform:scale(.35);opacity:.55}
  100%{transform:scale(1.5);opacity:0} }
@keyframes anim-gradient-move { 0%{background-position:0% 50%}
  50%{background-position:100% 50%} 100%{background-position:0% 50%} }
.anim-enter-pop{animation:anim-pop ease-out infinite}
.anim-enter-bounce{animation:anim-bounce ease-out infinite}
.anim-enter-slide_up{animation:anim-slide-up ease-out infinite}
.anim-enter-slide_left{animation:anim-slide-left ease-out infinite}
.anim-enter-slide_right{animation:anim-slide-right ease-out infinite}
.anim-enter-flip{animation:anim-flip ease-out infinite}
.anim-enter-fade_zoom{animation:anim-fade-zoom ease-out infinite}
.anim-enter-none{animation:none}
.anim-motion-zoom_in{animation:anim-zoom-in ease-in-out infinite alternate}
.anim-motion-zoom_out{animation:anim-zoom-out ease-in-out infinite alternate}
.anim-motion-pan_left{animation:anim-pan-left ease-in-out infinite alternate}
.anim-motion-pan_right{animation:anim-pan-right ease-in-out infinite alternate}
.anim-motion-pan_up{animation:anim-pan-up ease-in-out infinite alternate}
.anim-motion-pan_down{animation:anim-pan-down ease-in-out infinite alternate}
.anim-motion-none{animation:none}
.anim-text-pop{animation:anim-pop ease-out infinite}
.anim-text-bounce{animation:anim-bounce ease-out infinite}
.anim-text-slide_up{animation:anim-slide-up ease-out infinite}
.anim-text-fade{animation:anim-fade ease-out infinite}
.anim-text-glow{animation:anim-glow ease-in-out infinite}
.anim-text-typewriter{overflow:hidden;white-space:nowrap;vertical-align:bottom;text-align:left;
  animation:anim-typewriter steps(14,end) infinite}
.anim-text-none{animation:none}
.anim-text-word{display:inline-block;animation:anim-word ease-out infinite}
.anim-fx-confetti{position:absolute;top:-4px;border-radius:1px;
  animation:anim-confetti-fall linear infinite}
.anim-fx-star{position:absolute;color:#FFF3D6;
  animation:anim-star-twinkle ease-in-out infinite}
.anim-fx-shape{position:absolute;border:2px solid;border-radius:3px;opacity:.55;
  animation:anim-shape-spin linear infinite}
.anim-fx-pulse{position:absolute;inset:18%;border:3px solid #ffffff88;
  border-radius:9999px;animation:anim-pulse-ring ease-out infinite}
.anim-fx-gradient{position:absolute;inset:0;opacity:.65;
  background:linear-gradient(120deg,#1E6FDB,#7B2D8B,#D92323,#F5C518);
  background-size:300% 300%;animation:anim-gradient-move ease-in-out infinite}
@media (prefers-reduced-motion: reduce) {
  [class*="anim-enter-"],[class*="anim-motion-"],[class*="anim-text-"],
  [class*="anim-fx-"]{animation:none !important}
}
`;
