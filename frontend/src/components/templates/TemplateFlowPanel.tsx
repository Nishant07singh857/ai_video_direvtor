'use client';

import { useMemo, useState } from 'react';
import {
  AlertCircle, Clapperboard, Film, Image as ImageIcon, LayoutTemplate,
  Loader2, RefreshCw, Sparkles, Wand2,
} from 'lucide-react';
import {
  CreateTemplateFromVideoRequest,
  ExtractedTemplate,
  TemplateGenerateResult,
  TemplateMatchAssignment,
  TemplateMatchResult,
  TemplateMediaSelectionRequest,
  TemplateSlot,
  TemplateWarning,
  createTemplateFromVideo,
  generateTemplateTimeline,
  getTemplate,
  matchTemplateMedia,
} from '@/lib/api';
import { MediaAsset } from '@/types';

interface TemplateFlowPanelProps {
  projectId: string;
  /** Project media from the page's media bin state (single source). */
  media: MediaAsset[];
  mediaLoading?: boolean;
  /** Called after generate so the page refetches its timeline list. */
  onTimelineGenerated?: () => void | Promise<unknown>;
}

type Busy = 'extract' | 'reload' | 'match' | 'generate' | null;

function errorStatus(error: unknown): number | undefined {
  if (typeof error === 'object' && error !== null && 'response' in error) {
    return (error as { response?: { status?: number } }).response?.status;
  }
  return undefined;
}

function errorDetail(error: unknown, fallback: string): string {
  const status = errorStatus(error);
  if (status === 404 || status === 501) {
    return `This template step is not available on the server yet (${status}). Nothing was created.`;
  }
  if (typeof error === 'object' && error !== null) {
    const data = (error as { response?: { data?: { detail?: unknown; message?: unknown } } })
      .response?.data;
    if (typeof data?.detail === 'string' && data.detail) {
      try {
        const parsed = JSON.parse(data.detail) as { message?: unknown; unfilled_slots?: unknown };
        if (typeof parsed.message === 'string') {
          const unfilled = Array.isArray(parsed.unfilled_slots)
            ? ` Unfilled slots: ${parsed.unfilled_slots.map((i) => `#${Number(i) + 1}`).join(', ')}.`
            : '';
          return parsed.message + unfilled;
        }
      } catch { /* plain-text detail */ }
      return data.detail;
    }
    if (typeof data?.message === 'string' && data.message) return data.message;
    if (error instanceof Error && error.message) return error.message;
  }
  return fallback;
}

function isReady(asset: MediaAsset): boolean {
  return asset.status === 'ready' || asset.status === 'uploaded';
}

function unwrapTemplate(data: ExtractedTemplate | undefined): ExtractedTemplate | null {
  if (!data || typeof data !== 'object') return null;
  return data.template && typeof data.template === 'object' ? data.template : data;
}

function templateIdOf(template: ExtractedTemplate | null): string {
  return template?.id ?? template?.template_id ?? '';
}

function slotsOf(template: ExtractedTemplate | null): TemplateSlot[] {
  if (!template) return [];
  const slots = template.slots ?? template.media_slots ?? template.template_slots;
  if (!Array.isArray(slots)) return [];
  return [...slots].sort(
    (a, b) => (a.slot_index ?? a.index ?? 0) - (b.slot_index ?? b.index ?? 0)
  );
}

function slotRole(slot: TemplateSlot): string {
  const role = slot.role ?? slot.target_theme ?? slot.theme ?? slot.label;
  return typeof role === 'string' && role.trim() ? role : 'media slot';
}

function slotDuration(slot: TemplateSlot): number | null {
  const value = slot.duration ?? slot.duration_seconds ?? slot.target_duration;
  if (typeof value === 'number' && Number.isFinite(value) && value > 0) return value;
  if (
    typeof slot.start_time === 'number' &&
    typeof slot.end_time === 'number' &&
    slot.end_time > slot.start_time
  ) {
    return slot.end_time - slot.start_time;
  }
  return null;
}

function slotTextHint(slot: TemplateSlot): string {
  const hint = slot.text_placeholder ?? slot.placeholder ?? slot.text ?? slot.default_text;
  return typeof hint === 'string' ? hint : '';
}

function formatSeconds(value: number | null | undefined): string | null {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return null;
  return `${value.toFixed(1)}s`;
}

function formatScore(value: number | null | undefined): string | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  return value <= 1 ? `${Math.round(value * 100)}%` : `${Math.round(value)}%`;
}

function warningText(warning: TemplateWarning): string {
  if (typeof warning === 'string') return warning;
  return warning.message ?? warning.detail ?? JSON.stringify(warning);
}

function assignmentsOf(result: TemplateMatchResult | null): TemplateMatchAssignment[] {
  if (!result) return [];
  const list = result.assignments ?? result.matches ?? result.slots;
  return Array.isArray(list) ? list : [];
}

export function TemplateFlowPanel({
  projectId,
  media,
  mediaLoading = false,
  onTimelineGenerated,
}: TemplateFlowPanelProps) {
  const [sourceId, setSourceId] = useState('');
  const [name, setName] = useState('');
  const [template, setTemplate] = useState<ExtractedTemplate | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [texts, setTexts] = useState<string[]>([]);
  const [extractWarnings, setExtractWarnings] = useState<string[]>([]);
  const [match, setMatch] = useState<TemplateMatchResult | null>(null);
  const [generated, setGenerated] = useState<TemplateGenerateResult | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const videos = useMemo(() => media.filter((item) => item.media_type === 'video'), [media]);
  const source = videos.find((item) => item.id === sourceId);
  const templateId = templateIdOf(template);
  const slots = useMemo(() => slotsOf(template), [template]);
  // Own footage: photos and videos, never the template source itself.
  const ownMedia = useMemo(
    () =>
      media.filter(
        (item) =>
          (item.media_type === 'video' || item.media_type === 'image') &&
          item.id !== sourceId
      ),
    [media, sourceId]
  );
  const selectedReady = selectedIds.filter((id) => {
    const asset = media.find((item) => item.id === id);
    return asset ? isReady(asset) : false;
  });
  const insufficient = slots.length > 0 && selectedReady.length < slots.length;
  const assignments = assignmentsOf(match);
  const matchWarnings = (match?.warnings ?? []).map(warningText);
  const overallScore = formatScore(match?.overall_score ?? match?.average_score ?? match?.score);
  const generatedTimelineId =
    generated?.timeline_id ?? generated?.timeline?.id ?? generated?.id ?? '';
  const generatedDuration = formatSeconds(
    generated?.total_duration ??
      generated?.duration ??
      generated?.timeline?.total_duration ??
      generated?.timeline?.duration
  );

  const applyTemplate = (data: ExtractedTemplate | undefined, verb: string) => {
    const next = unwrapTemplate(data);
    if (!next || !templateIdOf(next)) {
      setError(`The server ${verb} but returned no template id, so the flow cannot continue.`);
      return false;
    }
    const nextSlots = slotsOf(next);
    setExtractWarnings((data?.warnings ?? []).map(warningText));
    setTemplate(next);
    setTexts(nextSlots.map(() => ''));
    setMatch(null);
    setGenerated(null);
    if (nextSlots.length === 0) {
      setNotice(
        'Template saved, but the server reported no slots for it. Matching needs at least one slot — try a different template video.'
      );
    } else {
      setNotice(
        `Template "${next.name ?? name.trim() ?? 'untitled'}" ready with ${nextSlots.length} slot${nextSlots.length === 1 ? '' : 's'}. Pick your own photos or videos next.`
      );
    }
    return true;
  };

  const handleExtract = async () => {
    if (!source) return;
    setBusy('extract');
    setError(null);
    setNotice(null);
    const body: CreateTemplateFromVideoRequest = {
      project_id: projectId,
      media_asset_id: source.id,
      name: name.trim() || source.original_filename.replace(/\.[^.]+$/, ''),
    };
    try {
      const res = await createTemplateFromVideo(body);
      applyTemplate(res.data, 'answered the extract request');
      // The source can no longer double as own footage.
      setSelectedIds((current) => current.filter((id) => id !== source.id));
    } catch (err) {
      setError(errorDetail(err, 'Template extraction failed.'));
    } finally {
      setBusy(null);
    }
  };

  const handleReload = async () => {
    if (!templateId) return;
    setBusy('reload');
    setError(null);
    try {
      const res = await getTemplate(templateId);
      applyTemplate(res.data, 'answered the reload request');
    } catch (err) {
      setError(errorDetail(err, 'Could not reload this template.'));
    } finally {
      setBusy(null);
    }
  };

  const selectionBody = (): TemplateMediaSelectionRequest => ({
    project_id: projectId,
    media_asset_ids: selectedReady,
    // Keyed by slot_index; blank slots are omitted (no text layer).
    texts: Object.fromEntries(
      slots
        .map((slot, index) => [String(slot.slot_index ?? index), (texts[index] ?? '').trim()])
        .filter(([, value]) => value)
    ),
  });

  const handleMatch = async () => {
    if (!templateId || selectedReady.length === 0) return;
    setBusy('match');
    setError(null);
    setNotice(null);
    try {
      const res = await matchTemplateMedia(templateId, selectionBody());
      setMatch(res.data ?? {});
      if (assignmentsOf(res.data ?? {}).length === 0) {
        setNotice('The server returned no slot assignments for this selection.');
      }
    } catch (err) {
      setMatch(null);
      setError(errorDetail(err, 'Match preview failed.'));
    } finally {
      setBusy(null);
    }
  };

  const handleGenerate = async () => {
    if (!templateId || selectedReady.length === 0) return;
    setBusy('generate');
    setError(null);
    setNotice(null);
    try {
      const res = await generateTemplateTimeline(templateId, selectionBody());
      setGenerated(res.data ?? {});
      setNotice('Timeline generated from the template. It is now in the timeline versions list.');
      await onTimelineGenerated?.();
    } catch (err) {
      setGenerated(null);
      setError(errorDetail(err, 'Timeline generation failed.'));
    } finally {
      setBusy(null);
    }
  };

  const toggleSelected = (id: string, checked: boolean) => {
    setSelectedIds((current) =>
      checked ? [...current, id] : current.filter((item) => item !== id)
    );
    // A changed selection makes any earlier preview stale.
    setMatch(null);
    setGenerated(null);
  };

  const setTextAt = (index: number, value: string) => {
    setTexts((current) => slots.map((_, i) => (i === index ? value : current[i] ?? '')));
    setMatch(null);
    setGenerated(null);
  };

  const assetName = (id: string | null | undefined): string => {
    if (!id) return '(unassigned)';
    return media.find((item) => item.id === id)?.original_filename ?? id;
  };

  return (
    <div className="flex h-full flex-col overflow-hidden rounded border border-neutral-800 bg-neutral-900 text-neutral-200">
      <div className="flex items-center justify-between border-b border-neutral-800 bg-neutral-950 p-2.5">
        <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-neutral-400">
          <LayoutTemplate size={13} /> Template from video
        </h2>
        {templateId && (
          <button
            onClick={() => void handleReload()}
            disabled={busy !== null}
            className="rounded bg-neutral-700 px-2 py-0.5 text-[11px] text-white hover:bg-neutral-600 disabled:opacity-50"
            title="Reload the extracted template from the server"
          >
            <RefreshCw size={11} className={busy === 'reload' ? 'animate-spin' : ''} />
          </button>
        )}
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto p-3">
        <p className="text-[11px] leading-5 text-neutral-400">
          Turn one uploaded video into a reusable template, then fill its slots
          with your own photos or videos and text.
        </p>

        {error && (
          <div className="flex items-start gap-1.5 rounded border border-rose-800 bg-rose-950/40 p-2.5 text-[11px] leading-5 text-rose-200" role="alert">
            <AlertCircle size={13} className="mt-0.5 shrink-0" />
            <span className="flex-1">{error}</span>
          </div>
        )}
        {notice && !error && (
          <p className="text-[11px] leading-5 text-emerald-400" role="status">{notice}</p>
        )}

        <section>
          <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
            1 · Template video
          </h3>
          {mediaLoading ? (
            <div className="flex items-center gap-2 text-xs text-neutral-400">
              <Loader2 size={13} className="animate-spin" /> Loading project media…
            </div>
          ) : videos.length === 0 ? (
            <p className="rounded bg-neutral-800/60 p-2.5 text-[11px] leading-5 text-neutral-400">
              No videos in this project yet. Import the video you want to copy
              through the media bin, then come back here.
            </p>
          ) : (
            <>
              <label className="director-label" htmlFor="template-source">Video to copy</label>
              <select
                id="template-source"
                className="director-input"
                value={sourceId}
                onChange={(event) => setSourceId(event.target.value)}
                disabled={busy !== null}
              >
                <option value="">Select a video…</option>
                {videos.map((item) => (
                  <option key={item.id} value={item.id} disabled={!isReady(item)}>
                    {item.original_filename}{isReady(item) ? '' : ` (${item.status})`}
                  </option>
                ))}
              </select>
              <label className="director-label mt-3" htmlFor="template-name">Template name</label>
              <input
                id="template-name"
                className="director-input"
                type="text"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder={source ? source.original_filename.replace(/\.[^.]+$/, '') : 'e.g. Product launch reel'}
                disabled={busy !== null}
              />
              {source && !isReady(source) && (
                <p className="mt-2 text-[11px] text-amber-200">
                  This video is still {source.status}; extraction needs it ready.
                </p>
              )}
              <button
                onClick={() => void handleExtract()}
                disabled={!source || !isReady(source) || busy !== null}
                className="mt-3 flex w-full items-center justify-center gap-1.5 rounded bg-blue-600 px-2 py-1.5 text-[11px] font-medium text-white hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy === 'extract' ? <Loader2 size={12} className="animate-spin" /> : <Wand2 size={12} />}
                {busy === 'extract' ? 'Extracting template…' : template ? 'Extract again' : 'Extract template'}
              </button>
              {busy === 'extract' && (
                <p className="mt-1.5 text-[11px] text-neutral-400">
                  Analysing cuts, pacing, and on-screen text. This can take a while.
                </p>
              )}
            </>
          )}
        </section>

        {template && (
          <section>
            <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
              Template slots ({slots.length})
            </h3>
            {template.name && (
              <p className="mb-1.5 truncate text-[11px] text-neutral-300">{template.name}</p>
            )}
            {extractWarnings.map((warning, index) => (
              <p key={`extract-warning-${index}`} className="mb-1.5 rounded border border-amber-800 bg-amber-950/40 p-2 text-[11px] leading-5 text-amber-200">
                {warning}
              </p>
            ))}
            {slots.length === 0 ? (
              <p className="rounded border border-amber-800 bg-amber-950/40 p-2.5 text-[11px] leading-5 text-amber-200" role="status">
                The server reported no slots for this template, so there is
                nothing to fill. Extract from a different video.
              </p>
            ) : (
              <ul className="space-y-1">
                {slots.map((slot, index) => {
                  const duration = formatSeconds(slotDuration(slot));
                  const hint = slotTextHint(slot);
                  return (
                    <li key={slot.id ?? slot.slot_id ?? `slot-${index}`} className="rounded bg-neutral-800/60 p-2 text-[11px]">
                      <div className="flex items-center gap-2">
                        <span className="shrink-0 text-neutral-400">#{index + 1}</span>
                        <span className="min-w-0 flex-1 truncate font-medium capitalize text-neutral-100">
                          {slotRole(slot)}
                        </span>
                        {slot.media_type && <span className="shrink-0 text-neutral-400">{slot.media_type}</span>}
                        {duration && <span className="shrink-0 tabular-nums text-neutral-400">{duration}</span>}
                      </div>
                      {hint && (
                        <div className="mt-0.5 truncate text-neutral-400" title={hint}>
                          Text in reference: “{hint}”
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        )}

        {template && slots.length > 0 && (
          <section>
            <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
              2 · Your photos &amp; videos ({selectedReady.length} selected)
            </h3>
            {ownMedia.length === 0 ? (
              <p className="rounded bg-neutral-800/60 p-2.5 text-[11px] leading-5 text-neutral-400">
                No other photos or videos in this project. Import your own
                footage through the media bin — the template video itself
                cannot fill its own slots.
              </p>
            ) : (
              <div className="max-h-48 overflow-y-auto">
                {ownMedia.map((item) => (
                  <label className="director-check" key={item.id}>
                    <input
                      type="checkbox"
                      checked={selectedIds.includes(item.id)}
                      disabled={!isReady(item) || busy !== null}
                      onChange={(event) => toggleSelected(item.id, event.target.checked)}
                    />
                    {item.media_type === 'video' ? (
                      <Film size={12} className="shrink-0 text-neutral-400" />
                    ) : (
                      <ImageIcon size={12} className="shrink-0 text-neutral-400" />
                    )}
                    <span className="min-w-0 flex-1 truncate text-[11px]">{item.original_filename}</span>
                    <span className="shrink-0 text-[10px] text-neutral-400">
                      {item.media_type}{isReady(item) ? '' : ` · ${item.status}`}
                    </span>
                  </label>
                ))}
              </div>
            )}
            {insufficient && (
              <p className="mt-2 rounded border border-amber-800 bg-amber-950/40 p-2 text-[11px] leading-5 text-amber-200" role="status">
                {selectedReady.length} of {slots.length} slots covered. Add{' '}
                {slots.length - selectedReady.length} more photo
                {slots.length - selectedReady.length === 1 ? '' : 's'} or video
                {slots.length - selectedReady.length === 1 ? '' : 's'} — assets are
                not reused across slots, so generation needs one per slot. The
                match preview still shows the partial assignment.
              </p>
            )}
          </section>
        )}

        {template && slots.length > 0 && (
          <section>
            <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
              3 · Text per slot
            </h3>
            <div className="space-y-2">
              {slots.map((slot, index) => {
                const hint = slotTextHint(slot);
                return (
                  <div key={slot.id ?? slot.slot_id ?? `text-${index}`}>
                    <label className="director-label" htmlFor={`template-text-${index}`}>
                      #{index + 1} · <span className="capitalize">{slotRole(slot)}</span>
                    </label>
                    <input
                      id={`template-text-${index}`}
                      className="director-input"
                      type="text"
                      value={texts[index] ?? ''}
                      onChange={(event) => setTextAt(index, event.target.value)}
                      placeholder={hint || 'Leave blank to keep the reference text'}
                      disabled={busy !== null}
                    />
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {template && slots.length > 0 && (
          <section>
            <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
              4 · Match &amp; generate
            </h3>
            <div className="flex gap-1.5">
              <button
                onClick={() => void handleMatch()}
                disabled={selectedReady.length === 0 || busy !== null}
                className="flex flex-1 items-center justify-center gap-1.5 rounded bg-neutral-700 px-2 py-1.5 text-[11px] font-medium text-white hover:bg-neutral-600 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy === 'match' ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}
                {busy === 'match' ? 'Matching…' : 'Preview match'}
              </button>
              <button
                onClick={() => void handleGenerate()}
                disabled={selectedReady.length === 0 || insufficient || busy !== null}
                className="flex flex-1 items-center justify-center gap-1.5 rounded bg-blue-600 px-2 py-1.5 text-[11px] font-medium text-white hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy === 'generate' ? <Loader2 size={12} className="animate-spin" /> : <Clapperboard size={12} />}
                {busy === 'generate' ? 'Generating…' : 'Generate timeline'}
              </button>
            </div>
            {selectedReady.length === 0 && (
              <p className="mt-1.5 text-[11px] text-neutral-400">
                Select at least one ready photo or video to match and generate.
              </p>
            )}
            {insufficient && selectedReady.length > 0 && (
              <p className="mt-1.5 text-[11px] text-neutral-400">
                Generate unlocks once every slot has its own photo or video.
              </p>
            )}

            {match && (
              <div className="mt-3">
                <div className="mb-1.5 flex items-center justify-between text-[11px]">
                  <span className="font-semibold uppercase tracking-wider text-neutral-400">
                    Match preview
                  </span>
                  {overallScore && <span className="text-neutral-400">Overall {overallScore}</span>}
                </div>
                {assignments.length === 0 ? (
                  <p className="text-[11px] text-neutral-400">
                    No assignments returned for this selection.
                  </p>
                ) : (
                  <ul className="space-y-1">
                    {assignments.map((assignment, index) => {
                      const slotIndex = assignment.slot_index ?? assignment.index ?? index;
                      const slot = slots[slotIndex];
                      const score = formatScore(
                        assignment.score ?? assignment.match_score ?? assignment.confidence
                      );
                      return (
                        <li key={`assignment-${slotIndex}-${index}`} className="rounded bg-neutral-800/60 p-2 text-[11px]">
                          <div className="flex items-center gap-2">
                            <span className="shrink-0 text-neutral-400">#{slotIndex + 1}</span>
                            <span className="min-w-0 flex-1 truncate">
                              <span className="capitalize text-neutral-400">
                                {assignment.role ?? (slot ? slotRole(slot) : 'slot')}
                              </span>
                              {' → '}
                              {assetName(assignment.media_asset_id ?? assignment.media_id ?? assignment.asset_id)}
                            </span>
                            {score && <span className="shrink-0 text-neutral-400">{score}</span>}
                          </div>
                          {assignment.text && (
                            <div className="mt-0.5 truncate text-neutral-400">“{assignment.text}”</div>
                          )}
                          {assignment.reason && (
                            <div className="mt-0.5 text-neutral-400">{assignment.reason}</div>
                          )}
                          {assignment.warning && (
                            <div className="mt-0.5 text-amber-200">{assignment.warning}</div>
                          )}
                          {assignment.matched_labels && assignment.matched_labels.length > 0 && (
                            <div className="mt-0.5 text-neutral-400">
                              Matched: {assignment.matched_labels.join(', ')}
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
                {match.unfilled_slots && match.unfilled_slots.length > 0 ? (
                  <p className="mt-1.5 text-[11px] text-amber-200">
                    Unfilled slots: {match.unfilled_slots.map((i) => `#${i + 1}`).join(', ')}.
                  </p>
                ) : assignments.length > 0 && assignments.length < slots.length ? (
                  <p className="mt-1.5 text-[11px] text-amber-200">
                    {slots.length - assignments.length} slot
                    {slots.length - assignments.length === 1 ? ' has' : 's have'} no
                    assignment in this preview.
                  </p>
                ) : null}
                {matchWarnings.length > 0 && (
                  <ul className="mt-2 space-y-1">
                    {matchWarnings.map((warning, index) => (
                      <li key={`warning-${index}`} className="rounded border border-amber-800 bg-amber-950/40 p-2 text-[11px] leading-5 text-amber-200">
                        {warning}
                      </li>
                    ))}
                  </ul>
                )}
                {match.message && <p className="mt-1.5 text-[11px] text-neutral-400">{match.message}</p>}
              </div>
            )}

            {generated && (
              <div className="mt-3 rounded border border-emerald-800 bg-emerald-950/40 p-2.5 text-[11px] leading-5 text-emerald-200" role="status">
                <div className="font-semibold">Timeline generated</div>
                {generatedTimelineId && <div>Timeline ID: {generatedTimelineId}</div>}
                {generatedDuration && <div>Duration: {generatedDuration}</div>}
                {(generated.warnings ?? []).map((warning, index) => (
                  <div key={`gen-warning-${index}`} className="text-amber-200">
                    {warningText(warning)}
                  </div>
                ))}
                {generated.message && <div>{generated.message}</div>}
                {!generatedTimelineId && !generated.message && (
                  <div>The server confirmed generation; check the Timeline tab for the new version.</div>
                )}
              </div>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
