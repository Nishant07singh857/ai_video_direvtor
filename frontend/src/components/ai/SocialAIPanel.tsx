'use client';

import { useState } from 'react';
import { Copy, Hash, Loader2, Scissors, Settings2, Sparkles } from 'lucide-react';
import { nleAdvancedApi, socialAiApiExt } from '@/lib/api';

type Platform = 'youtube' | 'instagram' | 'tiktok' | 'twitter' | 'linkedin';

const PLATFORMS: { value: Platform; label: string; color: string }[] = [
  { value: 'youtube', label: 'YouTube', color: 'text-red-400' },
  { value: 'instagram', label: 'Instagram', color: 'text-pink-400' },
  { value: 'tiktok', label: 'TikTok', color: 'text-cyan-400' },
  { value: 'twitter', label: 'Twitter / X', color: 'text-sky-400' },
  { value: 'linkedin', label: 'LinkedIn', color: 'text-blue-400' },
];

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  function doCopy() {
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    });
  }
  return (
    <button className="director-btn icon text-[11px]" onClick={doCopy} title="Copy to clipboard" aria-label="Copy to clipboard">
      <Copy size={12} />
      {copied && <span className="ml-1 text-emerald-400">Copied!</span>}
    </button>
  );
}

export function SocialAIPanel({ projectId, timelineId }: { projectId?: string; timelineId?: string }) {
  const [platform, setPlatform] = useState<Platform>('youtube');
  const [description, setDescription] = useState('');
  const [caption, setCaption] = useState('');
  const [hashtags, setHashtags] = useState<string[]>([]);
  const [tips, setTips] = useState<string[]>([]);
  const [shorts, setShorts] = useState<any[]>([]);
  const [loadingCaption, setLoadingCaption] = useState(false);
  const [loadingHashtags, setLoadingHashtags] = useState(false);
  const [loadingTips, setLoadingTips] = useState(false);
  const [loadingShorts, setLoadingShorts] = useState(false);
  const [error, setError] = useState('');

  async function generateCaption() {
    if (!description.trim()) { setError('Enter a description first.'); return; }
    setError('');
    setLoadingCaption(true);
    try {
      const data = await socialAiApiExt.generateCaption(description.trim(), platform);
      setCaption(data?.caption ?? '');
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Caption generation failed');
    } finally {
      setLoadingCaption(false);
    }
  }

  async function generateHashtags() {
    if (!description.trim()) { setError('Enter a description first.'); return; }
    setError('');
    setLoadingHashtags(true);
    try {
      const data = await socialAiApiExt.hashtags(description.trim(), platform);
      setHashtags(data?.hashtags ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Hashtag generation failed');
    } finally {
      setLoadingHashtags(false);
    }
  }

  async function platformOptimize() {
    if (!description.trim()) { setError('Enter a description first.'); return; }
    setError('');
    setLoadingTips(true);
    try {
      const data = await socialAiApiExt.platformOptimize(description.trim(), platform);
      setTips(data?.tips ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Optimization tips failed');
    } finally {
      setLoadingTips(false);
    }
  }

  async function sliceAutoShorts() {
    if (!timelineId) { setError('Select or generate a timeline first.'); return; }
    setError('');
    setLoadingShorts(true);
    try {
      const platArg = platform === 'youtube' ? 'youtube_shorts' : platform === 'instagram' ? 'instagram_reels' : platform;
      const data = await nleAdvancedApi.autoShorts(timelineId, platArg, 3, 45);
      setShorts(data?.shorts ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Auto-shorts slicing failed');
    } finally {
      setLoadingShorts(false);
    }
  }

  const selectedPlatform = PLATFORMS.find(p => p.value === platform)!;

  return (
    <div className="space-y-4 text-sm">
      <div className="director-kicker">Social AI</div>

      <div>
        <label className="director-label">Platform</label>
        <div className="director-tabs flex-wrap mt-1">
          {PLATFORMS.map(p => (
            <button
              key={p.value}
              aria-pressed={platform === p.value}
              onClick={() => setPlatform(p.value)}
              className={platform === p.value ? p.color : ''}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>

      <div>
        <label className="director-label">Video Description</label>
        <textarea aria-label="Video Description"
          className="director-input mt-1 h-20 resize-none"
          placeholder={`Describe your ${selectedPlatform.label} video content…`}
          value={description}
          onChange={e => { setDescription(e.target.value); setError(''); }}
        />
      </div>

      {error && <p className="text-[11px] text-rose-400">{error}</p>}

      <div className="grid grid-cols-2 gap-2">
        <button className="director-btn text-[11px]" onClick={() => void generateCaption()} disabled={loadingCaption}>
          {loadingCaption ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}
          Caption
        </button>
        <button className="director-btn text-[11px]" onClick={() => void generateHashtags()} disabled={loadingHashtags}>
          {loadingHashtags ? <Loader2 size={12} className="animate-spin" /> : <Hash size={12} />}
          Hashtags
        </button>
        <button className="director-btn text-[11px]" onClick={() => void platformOptimize()} disabled={loadingTips}>
          {loadingTips ? <Loader2 size={12} className="animate-spin" /> : <Settings2 size={12} />}
          Optimize
        </button>
        <button className="director-btn text-[11px]" onClick={() => void sliceAutoShorts()} disabled={loadingShorts || !timelineId}>
          {loadingShorts ? <Loader2 size={12} className="animate-spin" /> : <Scissors size={12} />}
          Auto Shorts
        </button>
      </div>

      {caption && (
        <div className="rounded-md border border-[#29313b] bg-[#0f1419] p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className={`text-[11px] font-semibold ${selectedPlatform.color}`}>
              {selectedPlatform.label} Caption
            </span>
            <CopyButton text={caption} />
          </div>
          <p className="text-[12px] director-muted leading-relaxed whitespace-pre-wrap">{caption}</p>
        </div>
      )}

      {hashtags.length > 0 && (
        <div className="rounded-md border border-[#29313b] bg-[#0f1419] p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className={`text-[11px] font-semibold ${selectedPlatform.color}`}>Hashtags</span>
            <CopyButton text={hashtags.join(' ')} />
          </div>
          <div className="flex flex-wrap gap-1.5">
            {hashtags.map(tag => (
              <span key={tag} className="rounded-full bg-[#1a2230] px-2 py-0.5 text-[11px] text-sky-300">
                {tag.startsWith('#') ? tag : `#${tag}`}
              </span>
            ))}
          </div>
        </div>
      )}

      {tips.length > 0 && (
        <div className="rounded-md border border-[#29313b] bg-[#0f1419] p-3 space-y-2">
          <span className={`text-[11px] font-semibold ${selectedPlatform.color}`}>
            {selectedPlatform.label} Optimization Tips
          </span>
          <ul className="mt-2 space-y-1.5">
            {tips.map((tip, i) => (
              <li key={i} className="flex gap-2 text-[11px] director-muted">
                <span className={`shrink-0 font-bold ${selectedPlatform.color}`}>{i + 1}.</span>
                <span>{tip}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {shorts.length > 0 && (
        <div className="rounded-md border border-[#29313b] bg-[#0f1419] p-3 space-y-2">
          <span className={`text-[11px] font-semibold ${selectedPlatform.color}`}>
            Auto-Sliced Shorts ({shorts.length})
          </span>
          <div className="space-y-2">
            {shorts.map((s) => (
              <div key={s.short_index} className="rounded bg-[#151c24] p-2 text-[11px] space-y-1">
                <div className="flex justify-between font-semibold text-neutral-200">
                  <span>{s.title}</span>
                  <span>{s.start_time}s – {s.end_time}s ({s.aspect_ratio})</span>
                </div>
                <div className="text-neutral-400 truncate">VF: {s.ffmpeg_vf}</div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
