'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Download, Loader2, Sparkles, Upload } from 'lucide-react';
import {
  applyCatalogTemplate, errorMessage, getIntegrationsStatus,
  listTemplateCatalog, mediaApi, renderingApi, runAutoEditor,
  type AutoEditorResult, type CatalogTemplate, type IntegrationsStatus,
} from '@/lib/api';
import type { MediaAsset } from '@/types';
import {
  BackgroundPanel, DEFAULT_BACKGROUND, type BackgroundState,
} from './BackgroundPanel';
import { AnimationPanel, DEFAULT_ANIMATION } from './AnimationPanel';
import type { AnimationConfig } from '@/lib/api';

interface AutoProPanelProps {
  projectId: string;
  media: MediaAsset[];
  mediaLoading?: boolean;
  onMediaRefresh?: () => void | Promise<unknown>;
  onTimelineGenerated?: (timelineId?: string) => void | Promise<unknown>;
}

const GROUPS = [
  ['', 'Sab'], ['business', 'Business'], ['marketing', 'Ads'],
  ['travel', 'Travel'], ['personal', 'Personal'], ['3d_animation', '3D'],
] as const;

function isReady(asset: MediaAsset) {
  return asset.status === 'ready' || asset.status === 'uploaded';
}

export function AutoProPanel({
  projectId, media, mediaLoading, onMediaRefresh, onTimelineGenerated,
}: AutoProPanelProps) {
  const fileInput = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [instruction, setInstruction] = useState('');
  const [duration, setDuration] = useState(30);
  const [aspect, setAspect] = useState('9:16');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AutoEditorResult | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [catalog, setCatalog] = useState<CatalogTemplate[]>([]);
  const [catalogTotal, setCatalogTotal] = useState(0);
  const [sectionTotal, setSectionTotal] = useState(0);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const catalogRequest = useRef(0);
  const [group, setGroup] = useState('');
  const [section, setSection] = useState<'library' | 'instagram'>('library');
  const [search, setSearch] = useState('');
  const [templateSlug, setTemplateSlug] = useState<string | null>(null);
  const [integrations, setIntegrations] = useState<IntegrationsStatus | null>(null);
  const [integrationsFailed, setIntegrationsFailed] = useState(false);
  const [background, setBackground] = useState<BackgroundState>(
    DEFAULT_BACKGROUND);
  // Animation default ON, Mazedaar -- video static/sad na lage.
  const [animation, setAnimation] = useState<AnimationConfig>(
    DEFAULT_ANIMATION);

  useEffect(() => {
    getIntegrationsStatus()
      .then((resp) => setIntegrations(resp.data))
      .catch(() => setIntegrationsFailed(true));
  }, []);

  const PAGE = 48;
  const loadCatalog = useCallback(async (offset = 0) => {
    const requestId = ++catalogRequest.current;
    setCatalogLoading(true);
    try {
      const resp = await listTemplateCatalog({
        section, group: section === 'library' ? (group || undefined) : undefined,
        q: search || undefined, limit: PAGE, offset,
      });
      if (requestId !== catalogRequest.current) return; // stale response
      setCatalog((cur) => offset === 0 ? resp.data.templates
        : [...cur, ...resp.data.templates.filter(t => !cur.some(x => x.slug === t.slug))]);
      setCatalogTotal(resp.data.catalog_total);
      setSectionTotal(resp.data.total);
      setCatalogError(null);
    } catch (e) {
      if (requestId !== catalogRequest.current) return;
      // Error is not "no templates": keep what we have, offer retry.
      setCatalogError(errorMessage(e, 'Templates load nahi hue'));
    } finally {
      if (requestId === catalogRequest.current) setCatalogLoading(false);
    }
  }, [group, search, section]);

  // Debounce search keystrokes; abort-by-sequence guards ordering.
  useEffect(() => {
    const t = setTimeout(() => { void loadCatalog(0); }, search ? 300 : 0);
    return () => clearTimeout(t);
  }, [loadCatalog, search]);
  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);

  const usableMedia = media.filter(
    (a) => a.media_type !== 'audio' && isReady(a));

  async function pollRender(jobId: string) {
    for (let i = 0; i < 150; i += 1) {
      const resp = await renderingApi.getRenderJob(projectId, jobId);
      const job = (resp.data?.job || resp.data) as Record<string, unknown>;
      const status = String(job?.status || '');
      if (status === 'completed' || status === 'succeeded') {
        const blob = await renderingApi.downloadRender(projectId, jobId);
        setPreviewUrl(URL.createObjectURL(blob.data));
        return;
      }
      if (status === 'failed' || status === 'cancelled') {
        throw new Error('Render fail ho gaya — Jobs tab me wajah dekho');
      }
      await new Promise((r) => setTimeout(r, 2000));
    }
    throw new Error('Render abhi chal raha hai — Jobs tab me dekho');
  }

  const uploadedRef = useRef<Map<string, string>>(new Map());
  async function makeVideo() {
    setBusy('generate'); setError(null); setResult(null); setPreviewUrl(null);
    try {
      // Reuse already-uploaded files on retry instead of duplicating.
      const uploaded: string[] = [];
      for (const file of files) {
        const key = `${file.name}:${file.size}:${file.lastModified}`;
        let id: string | undefined = uploadedRef.current.get(key);
        if (!id) {
          const resp = await mediaApi.upload(projectId, file);
          id = String(resp.data.id);
          uploadedRef.current.set(key, id);
        }
        uploaded.push(id);
      }
      if (uploaded.length) await onMediaRefresh?.();
      const ids = [...selectedIds, ...uploaded];
      if (!ids.length) throw new Error('Pehle photo ya video daalo');
      // Background: apni photo/video pehle upload, phir option bhejo.
      // Har template par lagta hai (template ho ya na ho).
      let backgroundAssetId: string | undefined;
      if (background.option.type === 'media') {
        if (background.file) {
          const key = `bg:${background.file.name}:${background.file.size}`
            + `:${background.file.lastModified}`;
          backgroundAssetId = uploadedRef.current.get(key);
          if (!backgroundAssetId) {
            const resp = await mediaApi.upload(projectId, background.file);
            backgroundAssetId = String(resp.data.id);
            uploadedRef.current.set(key, backgroundAssetId);
          }
          await onMediaRefresh?.();
        } else if (background.existingAssetId) {
          backgroundAssetId = background.existingAssetId;
        } else {
          throw new Error(
            'Apna background chuna hai par photo/video nahi diya — '
            + 'Background section me daalo ya pehle wala chuno');
        }
      }
      const backgroundFields = background.option.type !== 'none' ? {
        background: background.option,
        background_scope: background.scope,
        background_slot: background.scope === 'slot'
          ? background.slot : undefined,
        background_asset_id: backgroundAssetId,
      } : {};
      // Animation hamesha bhejo (OFF bhi) -- warna backend ka
      // default ON user ke OFF ko override kar dega.
      const resp = templateSlug
        ? await applyCatalogTemplate(templateSlug, {
            project_id: projectId, media_asset_ids: ids,
            instruction: instruction || undefined,
            render: 'export', duration_seconds: duration, aspect_ratio: aspect,
            animation,
            ...backgroundFields,
          })
        : await runAutoEditor(projectId, {
            instruction: instruction || 'best storyline se video banao',
            media_asset_ids: ids, duration_seconds: duration,
            aspect_ratio: aspect, render: 'export',
            animation,
            ...backgroundFields,
          });
      setResult(resp.data);
      await onTimelineGenerated?.(resp.data.timeline_id);
      if (resp.data.render_job_id) {
        setBusy('render');
        await pollRender(resp.data.render_job_id);
      } else {
        throw new Error('Timeline ban gayi lekin render queue nahi hua — Jobs tab se export karo.');
      }
    } catch (e) {
      setError(errorMessage(e, 'Video nahi ban paya'));
    } finally {
      setBusy(null);
    }
  }

  const canMake = (files.length > 0 || selectedIds.length > 0) && !busy;

  return (
    <div className="flex h-full flex-col overflow-hidden rounded border border-neutral-800 bg-neutral-900 text-neutral-200">
      <div className="border-b border-neutral-800 bg-neutral-950 p-2.5">
        <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-neutral-400">
          <Sparkles size={13} /> Video Banao — likhkar edit
        </h2>
        <p className="mt-1 text-[11px] text-neutral-400">
          Edit karna nahi aata? Koi baat nahi. Photo/video daalo, batao
          kaisa video chahiye, product khud pro editor ki tarah banayega.
        </p>
        <IntegrationChips status={integrations} failed={integrationsFailed} />
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto p-3">
        <section>
          <h3 className="director-label">1 · Photo / video daalo</h3>
          <button type="button" className="director-btn w-full py-4"
            onClick={() => fileInput.current?.click()}>
            <Upload size={16} /> Photo ya video chuno
          </button>
          <input ref={fileInput} type="file" multiple className="hidden"
            aria-label="Photo ya video upload karo" accept="image/*,video/*"
            onChange={(e) => {
              const picked = Array.from(e.target.files || [])
                .filter(f => f.type.startsWith('image/') || f.type.startsWith('video/'));
              setFiles((cur) => [...cur, ...picked.filter(f =>
                !cur.some(x => x.name === f.name && x.size === f.size
                  && x.lastModified === f.lastModified))]);
              e.target.value = '';
            }} />
          {files.map((f) => (
            <p key={`${f.name}:${f.size}:${f.lastModified}`}
              className="mt-1 flex items-center gap-2 text-[11px]">
              <span className="min-w-0 flex-1 truncate">
                {f.name} ({(f.size / 1024 / 1024).toFixed(1)} MB)
              </span>
              <button type="button" aria-label={`${f.name} hatao`}
                className="text-rose-300"
                onClick={() => setFiles(cur => cur.filter(x => x !== f))}>✕</button>
            </p>
          ))}
          {mediaLoading && <p className="mt-1 text-[11px] text-neutral-400">Media load ho raha hai…</p>}
          {usableMedia.length > 0 && (
            <div className="mt-2 space-y-1">
              <p className="text-[11px] text-neutral-400">Ya pehle se upload kiya hua chuno:</p>
              {usableMedia.map((a) => (
                <label key={a.id} className="director-check flex items-center gap-2 text-[11px]">
                  <input type="checkbox" checked={selectedIds.includes(a.id)}
                    onChange={(e) => setSelectedIds((cur) => e.target.checked
                      ? [...cur, a.id] : cur.filter((x) => x !== a.id))} />
                  <span className="truncate">{a.original_filename}</span>
                </label>
              ))}
            </div>
          )}
        </section>

        <section>
          <label className="director-label" htmlFor="auto-instruction">
            2 · Kaisa video banana hai?
          </label>
          <textarea id="auto-instruction" className="director-input w-full"
            rows={3} value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
            placeholder="Example: Monto jungle me jaye, phir hiran se mile, aakhir me dosti ho jaye, 30 second vertical, 3d animation" />
        </section>

        <section className="grid grid-cols-2 gap-2">
          <div>
            <span className="director-label">Length</span>
            <div className="director-tabs flex gap-1" role="group" aria-label="Video length">
              {[15, 30, 60].map((d) => (
                <button key={d} aria-pressed={duration === d}
                  onClick={() => setDuration(d)}>{d}s</button>
              ))}
            </div>
          </div>
          <div>
            <span className="director-label">Size</span>
            <div className="director-tabs flex gap-1" role="group" aria-label="Video size">
              {[['9:16', 'Reel'], ['16:9', 'YouTube'], ['1:1', 'Post']].map(([v, label]) => (
                <button key={v} aria-pressed={aspect === v}
                  onClick={() => setAspect(v)}>{label}</button>
              ))}
            </div>
          </div>
        </section>

        {templateSlug && (
          <p className="text-[11px] text-neutral-400">
            Template ke saath upar wali Length/Size instruction ke saath
            bheji jayegi; bina instruction ke template apna duration/size
            rakhega.
          </p>
        )}
        <section aria-label={section === 'instagram' ? 'Instagram Templates section' : 'Template library section'}>
          <h3 className="director-label">
            3 · Template chuno ({sectionTotal} templates
            {section === 'instagram' ? ' · Instagram' : ` · kul ${catalogTotal}`})
          </h3>
          <div className="director-tabs mb-2 flex gap-1" role="tablist" aria-label="Template section">
            <button type="button" role="tab" aria-selected={section === 'library'}
              onClick={() => setSection('library')}>Sab Templates</button>
            <button type="button" role="tab" aria-selected={section === 'instagram'}
              onClick={() => setSection('instagram')}>Instagram Templates</button>
          </div>
          {section === 'instagram' && (
            <p className="mb-2 text-[11px] text-neutral-400">
              Instagram trending reel formats — GRWM, POV, beat-sync,
              before/after, photo dump. Upload karo, template select karo,
              Video Banao — usi template ke anusaar reel ban jayegi.
            </p>
          )}
          <input className="director-input w-full" value={search}
            aria-label="Template khojo" placeholder="Template khojo — instagram, grwm, sale, shaadi…"
            onChange={(e) => setSearch(e.target.value)} />
          {section === 'library' && (
          <div className="director-tabs mt-2 flex flex-wrap gap-1" role="group" aria-label="Template category">
            {GROUPS.map(([v, label]) => (
              <button key={v} aria-pressed={group === v}
                onClick={() => setGroup(v)}>{label}</button>
            ))}
          </div>
          )}
          <div className="mt-2 grid grid-cols-2 gap-2">
            {catalog.map((t) => (
              <button key={t.slug} type="button"
                aria-pressed={templateSlug === t.slug}
                onClick={() => setTemplateSlug(
                  templateSlug === t.slug ? null : t.slug)}
                className={`overflow-hidden rounded border text-left ${
                  templateSlug === t.slug
                    ? 'border-emerald-400' : 'border-neutral-700'}`}>
                <span className="block h-12 p-1.5 text-[11px] font-semibold text-white"
                  style={{ background: `linear-gradient(135deg, ${t.preview_gradient?.[0] || '#334155'}, ${t.preview_gradient?.[1] || '#0f172a'})` }}>
                  {t.category_name}{t.three_d ? ' · 3D' : ''}
                </span>
                <span className="block p-1.5 text-[10px] text-neutral-300">
                  {t.name}<br />{t.aspect_ratio} · {t.duration_seconds}s · style card
                </span>
              </button>
            ))}
          </div>
          {catalogError && (
            <p role="alert" className="mt-2 rounded bg-rose-950 p-2 text-[11px] text-rose-200">
              {catalogError}{' '}
              <button type="button" className="underline"
                onClick={() => void loadCatalog(catalog.length)}>Retry</button>
            </p>
          )}
          {!catalogError && !catalogLoading && catalog.length === 0 && (
            <p className="mt-2 text-[11px] text-neutral-400">
              Is search/category me koi template nahi mila.
            </p>
          )}
          {catalog.length < sectionTotal && (
            <button type="button" className="director-btn mt-2 w-full"
              disabled={catalogLoading}
              onClick={() => void loadCatalog(catalog.length)}>
              {catalogLoading ? 'Load ho raha hai…'
                : `Aur templates dikhao (${catalog.length} of ${sectionTotal})`}
            </button>
          )}
          {templateSlug && (
            <p className="mt-1 text-[11px] text-emerald-300" role="status">
              Template chuna gaya — Video Banao dabane par tumhari photo/video lagegi.
            </p>
          )}
        </section>

        <BackgroundPanel value={background} onChange={setBackground}
          aspect={aspect}
          existingMedia={usableMedia.map((a) => ({
            id: a.id, original_filename: a.original_filename,
          }))} />

        <AnimationPanel value={animation} onChange={setAnimation}
          aspect={aspect} />

        <button type="button" className="director-btn primary w-full py-3 text-sm"
          disabled={!canMake} onClick={() => void makeVideo()}>
          {busy ? <Loader2 size={16} className="animate-spin" /> : <Sparkles size={16} />}
          {busy === 'render' ? 'Video ban raha hai…' : 'Video Banao'}
        </button>

        {error && <p role="alert" className="rounded bg-rose-950 p-2 text-[11px] text-rose-200">{error}</p>}

        {result && (
          <section className="space-y-2 rounded bg-emerald-950/60 p-2">
            <p role="status" className="text-[11px] text-emerald-200">
              {previewUrl
                ? `Video taiyaar hai${result.duration_seconds ? ` — ${Math.round(result.duration_seconds)}s` : ''}${result.aspect_ratio ? `, ${result.aspect_ratio}` : ''}`
                : busy === 'render'
                  ? 'Timeline ban gayi — video render ho raha hai…'
                  : 'Timeline ban gayi hai.'}
            </p>
            {previewUrl && (
              <>
                {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
                <video controls playsInline src={previewUrl} className="w-full rounded" />
                <a href={previewUrl} download="video-banao.mp4"
                  className="director-btn w-full">
                  <Download size={14} /> Download karo
                </a>
              </>
            )}
            <h3 className="director-label">Kya-kya kiya</h3>
            <ul className="space-y-1 text-[11px]">
              {(result.explanations || []).map((line, i) => (
                <li key={i} className="rounded bg-neutral-800/60 p-1.5">{line}</li>
              ))}
            </ul>
            {(result.missing_requests || []).map((m) => (
              <p key={m.requested} className="rounded bg-amber-950 p-1.5 text-[11px] text-amber-200">
                {m.note}
              </p>
            ))}
            {(result.warnings || []).map((w) => (
              <p key={w} className="rounded bg-amber-950 p-1.5 text-[11px] text-amber-200">{w}</p>
            ))}
          </section>
        )}
      </div>
    </div>
  );
}


const CHIP_LABELS: Array<[string, string]> = [
  ['llm', 'LLM planner'],
  ['perception', 'Perception (YOLO/OCR)'],
  ['transcription', 'Captions (Whisper)'],
  ['gpu_encoding', 'GPU encode'],
  ['blender', 'Blender 3D'],
  ['music', 'Music (upload)'],
  ['three_d_character_generation', '3D character generation'],
];

function IntegrationChips({ status, failed }: {
  status: IntegrationsStatus | null; failed: boolean;
}) {
  if (failed) {
    return (
      <p className="mt-2 text-[11px] text-amber-400">
        Integration status nahi mila — availability confirm nahi hai.
      </p>
    );
  }
  if (!status) {
    return <p className="mt-2 text-[11px] text-neutral-500">Status load ho raha hai…</p>;
  }
  return (
    <div className="mt-2 flex flex-wrap gap-1" aria-label="Integration status">
      {CHIP_LABELS.map(([key, label]) => {
        const entry = status.integrations[key];
        if (!entry) return null;
        const on = entry.status === 'available';
        return (
          <span key={key} title={entry.detail}
            className={`rounded-full border px-2 py-0.5 text-[10px] ${
              on
                ? 'border-emerald-700 text-emerald-300'
                : 'border-neutral-700 text-neutral-400'}`}>
            {label}: {on ? 'on' : entry.status.replace('_', ' ')}
          </span>
        );
      })}
    </div>
  );
}
