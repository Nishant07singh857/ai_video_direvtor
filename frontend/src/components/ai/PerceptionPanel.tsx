'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertCircle, Eye, Loader2, Play, RefreshCw } from 'lucide-react';
import {
  PerceptionEvent,
  PerceptionSummary,
  StoryCandidateSummary,
  getPerceptionEvents,
  getPerceptionSummary,
  runPerception,
} from '@/lib/api';

interface PerceptionPanelProps {
  projectId: string;
  /** Story candidates from the latest ai-director analyze response, if any. */
  storyCandidates?: StoryCandidateSummary[];
  selectedStoryId?: string;
  onSeek?: (timestamp: number) => void;
}

const KIND_ORDER = ['object_detection', 'ocr_text', 'transcript', 'dialogue'];
const KIND_LABELS: Record<string, string> = {
  object_detection: 'Detections',
  ocr_text: 'OCR text',
  dialogue: 'Transcript',
  detection: 'Detections',
  detections: 'Detections',
  object: 'Detections',
  objects: 'Detections',
  ocr: 'OCR text',
  text: 'OCR text',
  transcript: 'Transcript',
  speech: 'Transcript',
};

function errorStatus(error: unknown): number | undefined {
  if (typeof error === 'object' && error !== null && 'response' in error) {
    const response = (error as { response?: { status?: number } }).response;
    return response?.status;
  }
  return undefined;
}

function errorDetail(error: unknown, fallback: string): string {
  if (typeof error === 'object' && error !== null) {
    const data = (error as { response?: { data?: { detail?: unknown; message?: unknown } } })
      .response?.data;
    if (typeof data?.detail === 'string' && data.detail) return data.detail;
    if (typeof data?.message === 'string' && data.message) return data.message;
    if (error instanceof Error && error.message) return error.message;
  }
  return fallback;
}

function eventKind(event: PerceptionEvent): string {
  const raw = event.kind ?? event.event_type ?? event.type ?? event.category ?? 'other';
  return String(raw).toLowerCase();
}

function eventText(event: PerceptionEvent): string {
  // Detections carry the object in `label`; OCR/transcript carry the
  // recognised line in `text` (label is then speaker/language), so text wins.
  const text = event.text ?? event.transcript ?? event.label;
  if (typeof text === 'string' && text.trim()) return text;
  const meta = event.metadata ?? event.details;
  if (meta) {
    for (const key of ['label', 'text', 'transcript', 'name']) {
      const value = meta[key];
      if (typeof value === 'string' && value.trim()) return value;
    }
  }
  return '(no label reported)';
}

function eventTime(event: PerceptionEvent): number | null {
  const value = event.start_time ?? event.timestamp ?? event.time ?? event.start;
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function formatTime(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function formatConfidence(value: number | null | undefined): string | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  return value <= 1 ? `${Math.round(value * 100)}%` : `${Math.round(value)}%`;
}

function normalizeEvents(data: unknown): PerceptionEvent[] {
  if (Array.isArray(data)) return data as PerceptionEvent[];
  if (typeof data === 'object' && data !== null) {
    const record = data as Record<string, unknown>;
    if (Array.isArray(record.events)) return record.events as PerceptionEvent[];
    if (Array.isArray(record.items)) return record.items as PerceptionEvent[];
  }
  return [];
}

function normalizeSummary(data: unknown): PerceptionSummary | null {
  if (typeof data !== 'object' || data === null) return null;
  const summary = data as PerceptionSummary;
  return summary.summary && typeof summary.summary === 'object' ? summary.summary : summary;
}

export function PerceptionPanel({
  projectId,
  storyCandidates = [],
  selectedStoryId,
  onSeek,
}: PerceptionPanelProps) {
  const [events, setEvents] = useState<PerceptionEvent[]>([]);
  const [summary, setSummary] = useState<PerceptionSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [disabled, setDisabled] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [runMessage, setRunMessage] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [eventsRes, summaryRes] = await Promise.all([
        getPerceptionEvents(projectId),
        getPerceptionSummary(projectId),
      ]);
      setEvents(normalizeEvents(eventsRes.data));
      setSummary(normalizeSummary(summaryRes.data));
      setDisabled(null);
      setLoaded(true);
    } catch (err) {
      if (errorStatus(err) === 501) {
        // Honest disabled state: perception is not enabled in this
        // deployment, so there is nothing real to show.
        setDisabled(
          errorDetail(err, 'Perception is not enabled on this server (501).')
        );
        setEvents([]);
        setSummary(null);
      } else {
        setError(errorDetail(err, 'Could not load perception events.'));
      }
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    setRunMessage(null);
    try {
      const res = await runPerception(projectId);
      const data = res.data ?? {};
      const created =
        data.total_events_created ?? data.events_created ?? data.events_count ?? data.total_events;
      setRunMessage(
        data.message ||
          (typeof created === 'number'
            ? `Perception run finished: ${created} event${created === 1 ? '' : 's'} reported.`
            : 'Perception run finished. Refreshing events…')
      );
      await load();
    } catch (err) {
      if (errorStatus(err) === 501) {
        setDisabled(
          errorDetail(err, 'Perception is not enabled on this server (501).')
        );
      } else {
        setError(errorDetail(err, 'Perception run failed.'));
      }
    } finally {
      setRunning(false);
    }
  };

  const grouped = useMemo<Array<[string, PerceptionEvent[]]>>(() => {
    const groups = new Map<string, PerceptionEvent[]>();
    for (const event of events) {
      const kind = eventKind(event);
      const list = groups.get(kind) ?? [];
      list.push(event);
      groups.set(kind, list);
    }
    return Array.from(groups.entries()).sort(([a], [b]) => {
      const ai = KIND_ORDER.indexOf(a);
      const bi = KIND_ORDER.indexOf(b);
      return (ai === -1 ? KIND_ORDER.length : ai) - (bi === -1 ? KIND_ORDER.length : bi);
    });
  }, [events]);

  const summaryCounts =
    summary?.counts_by_kind ?? summary?.by_kind ?? summary?.kind_counts ?? null;
  const summaryTotal =
    summary?.event_count ?? summary?.total_events ?? summary?.total ?? summary?.count ?? null;
  // Reads work while perception is disabled (stored events stay visible);
  // only starting a new run is blocked, and the backend notes say so.
  const runBlocked = disabled !== null || summary?.perception_enabled === false;

  return (
    <div className="flex h-full flex-col overflow-hidden rounded border border-neutral-800 bg-neutral-900 text-neutral-200">
      <div className="flex items-center justify-between border-b border-neutral-800 bg-neutral-950 p-2.5">
        <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-neutral-400">
          <Eye size={13} /> Perception
        </h2>
        <div className="flex gap-1.5">
          <button
            onClick={() => void load()}
            disabled={loading || running}
            className="rounded bg-neutral-700 px-2 py-0.5 text-[11px] text-white hover:bg-neutral-600 disabled:opacity-50"
            title="Reload perception events"
          >
            <RefreshCw size={11} className={loading ? 'animate-spin' : ''} />
          </button>
          <button
            onClick={() => void handleRun()}
            disabled={running || loading || runBlocked}
            className="flex items-center gap-1 rounded bg-blue-600 px-2 py-0.5 text-[11px] text-white hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
            title={
              runBlocked
                ? 'Perception is disabled on this server'
                : 'Run perception over this project media'
            }
          >
            {running ? <Loader2 size={11} className="animate-spin" /> : <Play size={11} />}
            {running ? 'Running…' : 'Run perception'}
          </button>
        </div>
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto p-3">
        {disabled !== null && (
          <div className="rounded border border-amber-800 bg-amber-950/40 p-2.5 text-[11px] leading-5 text-amber-200" role="status">
            <div className="font-semibold">Perception is disabled</div>
            <p>{disabled}</p>
            <p className="text-amber-300/80">
              No detections, OCR, or transcript events can be produced until the
              server enables perception. Nothing is shown in its place.
            </p>
          </div>
        )}

        {error && (
          <div className="flex items-start gap-1.5 rounded border border-rose-800 bg-rose-950/40 p-2.5 text-[11px] leading-5 text-rose-200" role="alert">
            <AlertCircle size={13} className="mt-0.5 shrink-0" />
            <span className="flex-1">{error}</span>
            <button onClick={() => void load()} className="shrink-0 underline">
              Retry
            </button>
          </div>
        )}

        {runMessage && !error && (
          <p className="text-[11px] text-emerald-400" role="status">{runMessage}</p>
        )}

        {loading && !loaded && disabled === null && (
          <div className="flex items-center gap-2 text-xs text-neutral-400">
            <Loader2 size={13} className="animate-spin" /> Loading perception events…
          </div>
        )}

        {summary && (
          <section>
            <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
              Summary
            </h3>
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded bg-neutral-800/60 p-2">
                <div className="text-[10px] text-neutral-400">Total events</div>
                <div className="text-sm font-semibold">
                  {summaryTotal ?? events.length}
                </div>
              </div>
              {typeof summary.media_count === 'number' && (
                <div className="rounded bg-neutral-800/60 p-2">
                  <div className="text-[10px] text-neutral-400">Media analysed</div>
                  <div className="text-sm font-semibold">{summary.media_count}</div>
                </div>
              )}
              {summaryCounts &&
                Object.entries(summaryCounts).map(([kind, count]) => (
                  <div key={kind} className="rounded bg-neutral-800/60 p-2">
                    <div className="text-[10px] capitalize text-neutral-400">
                      {KIND_LABELS[kind.toLowerCase()] ?? kind}
                    </div>
                    <div className="text-sm font-semibold">{count}</div>
                  </div>
                ))}
            </div>
            {summary.status && (
              <p className="mt-1.5 text-[11px] text-neutral-400">Status: {summary.status}</p>
            )}
            {summary.message && (
              <p className="mt-1 text-[11px] text-neutral-400">{summary.message}</p>
            )}
            {summary.notes?.map((note) => (
              <p key={note} className="mt-1 text-[11px] leading-5 text-amber-200/90">
                {note}
              </p>
            ))}
            {(summary.last_run_at || summary.updated_at) && (
              <p className="mt-1 text-[11px] text-neutral-400">
                Last run: {summary.last_run_at ?? summary.updated_at}
              </p>
            )}
          </section>
        )}

        {loaded && disabled === null && events.length === 0 && !loading && (
          <p className="text-center text-xs text-neutral-400">
            No perception events yet for this project. Run perception to analyse
            its media.
          </p>
        )}

        {grouped.map(([kind, kindEvents]) => (
          <section key={kind}>
            <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
              {KIND_LABELS[kind] ?? kind} ({kindEvents.length})
            </h3>
            <ul className="space-y-1">
              {kindEvents.map((event, index) => {
                const time = eventTime(event);
                const confidence = formatConfidence(event.confidence ?? event.score);
                const key = event.id ?? `${kind}-${index}`;
                const body = (
                  <>
                    <span className="min-w-0 flex-1 truncate text-left">
                      {eventText(event)}
                    </span>
                    {confidence && (
                      <span className="shrink-0 text-neutral-400">{confidence}</span>
                    )}
                    {time !== null && (
                      <span className="shrink-0 tabular-nums text-neutral-400">
                        {formatTime(time)}
                      </span>
                    )}
                  </>
                );
                return (
                  <li key={key}>
                    {onSeek && time !== null ? (
                      <button
                        onClick={() => onSeek(time)}
                        className="flex w-full items-center gap-2 rounded bg-neutral-800/60 p-1.5 text-[11px] hover:bg-neutral-800"
                        title="Seek monitor to this event"
                      >
                        {body}
                      </button>
                    ) : (
                      <div className="flex items-center gap-2 rounded bg-neutral-800/60 p-1.5 text-[11px]">
                        {body}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </section>
        ))}

        {storyCandidates.length > 0 && (
          <section className="border-t border-neutral-800 pt-3">
            <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
              Story candidates ({storyCandidates.length})
            </h3>
            <ul className="space-y-1">
              {storyCandidates.map((candidate, index) => {
                const confidence = formatConfidence(candidate.confidence);
                const mode = candidate.mode ?? candidate.structure_type;
                const selected =
                  candidate.id !== undefined && candidate.id === selectedStoryId;
                return (
                  <li
                    key={candidate.id ?? `story-${index}`}
                    className={`rounded p-1.5 text-[11px] ${
                      selected
                        ? 'border border-blue-700 bg-blue-950/40'
                        : 'bg-neutral-800/60'
                    }`}
                  >
                    <div className="flex items-center gap-2">
                      <span className="min-w-0 flex-1 truncate font-medium text-neutral-100">
                        {candidate.title || '(untitled candidate)'}
                      </span>
                      {selected && (
                        <span className="shrink-0 text-blue-300">selected</span>
                      )}
                      {confidence && (
                        <span className="shrink-0 text-neutral-400">{confidence}</span>
                      )}
                    </div>
                    {(mode || candidate.status || candidate.perception_event_count) && (
                      <div className="mt-0.5 text-neutral-400">
                        {mode ? `Mode: ${mode}` : `Status: ${candidate.status}`}
                        {typeof candidate.perception_event_count === 'number' &&
                          candidate.perception_event_count > 0 &&
                          ` · ${candidate.perception_event_count} perception events`}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
            <p className="mt-1.5 text-[10px] text-neutral-600">
              From the latest AI Director analysis in this session.
            </p>
          </section>
        )}
      </div>
    </div>
  );
}
