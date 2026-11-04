'use client';

import { useState } from 'react';
import { Copy, Hash, Loader2, Settings2, Sparkles } from 'lucide-react';
import { socialAiApiExt } from '@/lib/api';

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
    <button className="director-btn icon text-[11px]" onClick={doCopy} title="Copy to clipboard">
      <Copy size={12} />
      {copied && <span className="ml-1 text-emerald-400">Copied!</span>}
    </button>
  );
}

export function SocialAIPanel({ projectId }: { projectId?: string }) {
  const [platform, setPlatform] = useState<Platform>('youtube');
  const [description, setDescription] = useState('');
  const [caption, setCaption] = useState('');
  const [hashtags, setHashtags] = useState<string[]>([]);
  const [tips, setTips] = useState<string[]>([]);
  const [loadingCaption, setLoadingCaption] = useState(false);
  const [loadingHashtags, setLoadingHashtags] = useState(false);
  const [loadingTips, setLoadingTips] = useState(false);
  const [error, setError] = useState('');

  async function generateCaption() {
    if (!description.trim()) { setError('Enter a description first.'); return; }
    setError('');
    setLoadingCaption(true);
    try {
      const res = await socialAiApiExt.generateCaption(description.trim(), platform);
      setCaption(res.data?.caption ?? '');
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'Caption generation failed');
    } finally {
      setLoadingCaption(false);
    }
  }

  async function generateHashtags() {
    if (!description.trim()) { setError('Enter a description first.'); return; }
    setError('');
    setLoadingHashtags(true);
    try {
      const res = await socialAiApiExt.hashtags(description.trim(), platform);
      setHashtags(res.data?.hashtags ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'Hashtag generation failed');
    } finally {
      setLoadingHashtags(false);
    }
  }

  async function platformOptimize() {
    if (!description.trim()) { setError('Enter a description first.'); return; }
    setError('');
    setLoadingTips(true);
    try {
      const res = await socialAiApiExt.platformOptimize(description.trim(), platform);
      setTips(res.data?.tips ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'Optimization tips failed');
    } finally {
      setLoadingTips(false);
    }
  }

  const selectedPlatform = PLATFORMS.find(p => p.value === platform)!;

  return (
    <div className="space-y-4 text-sm">
      <div className="director-kicker">Social AI</div>

      {/* Platform Selector */}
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

      {/* Description Input */}
      <div>
        <label className="director-label">Video Description</label>
        <textarea
          className="director-input mt-1 h-20 resize-none"
          placeholder={`Describe your ${selectedPlatform.label} video content…`}
          value={description}
          onChange={e => { setDescription(e.target.value); setError(''); }}
        />
      </div>

      {error && <p className="text-[11px] text-rose-400">{error}</p>}

      {/* Action Buttons */}
      <div className="grid grid-cols-3 gap-2">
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
      </div>

      {/* Caption Result */}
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

      {/* Hashtags Result */}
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

      {/* Optimization Tips */}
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
    </div>
  );
}
