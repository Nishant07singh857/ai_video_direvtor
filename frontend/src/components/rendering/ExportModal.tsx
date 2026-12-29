'use client';

import React, { useState, useEffect, useRef, useCallback } from 'react';
import { X, Check, Download, AlertCircle, Loader2, Ban } from 'lucide-react';
import { errorMessage as apiErrorMessage, renderingApi } from '@/lib/api';
import { useFocusTrap } from '@/lib/useFocusTrap';

export interface ExportPresetConfig {
  id: string;
  name: string;
  icon: string;
  description: string;
  badge: string;
  aspect: string;
}

// Presentation metadata only (icon/badge/aspect). Encoding parameters live
// solely in the backend canonical preset table (video_engine CANONICAL_EXPORT_PRESETS);
// every id below must exist there (contract-tested).
export const EXPORT_PRESETS: ExportPresetConfig[] = [
  {
    id: 'youtube_1080p',
    name: 'YouTube 1080p',
    icon: '🎬',
    description: '1920×1080 Full HD • 16:9 • High Quality H.264',
    badge: '1080p',
    aspect: '16:9',
  },
  {
    id: 'youtube_4k',
    name: 'YouTube 4K',
    icon: '4K',
    description: '3840×2160 Ultra HD • 16:9 • Master Render',
    badge: 'UHD 4K',
    aspect: '16:9',
  },
  {
    id: 'instagram_reels',
    name: 'Instagram Reels',
    icon: '📱',
    description: '1080×1920 Vertical • 9:16 • Mobile Feed Optimized',
    badge: 'Reels',
    aspect: '9:16',
  },
  {
    id: 'tiktok',
    name: 'TikTok',
    icon: '🎵',
    description: '1080×1920 Vertical • 9:16 • Fast Bitrate & Audio',
    badge: 'TikTok',
    aspect: '9:16',
  },
  {
    id: 'twitter',
    name: 'Twitter / X',
    icon: '🐦',
    description: '1280×720 Streamlined • Web & Feed Friendly',
    badge: 'X / Twitter',
    aspect: '16:9',
  },
  {
    id: 'podcast_audio',
    name: 'Podcast Audio',
    icon: '🎙',
    description: 'Stereo Audio Mixdown • 320 kbps MP3 / AAC',
    badge: 'Audio Only',
    aspect: 'Audio',
  },
];

export interface ProgressStreamPayload {
  job_id?: string;
  status?: string;
  progress?: number;
  progress_pct?: number;
  current_frame?: number | null;
  estimated_remaining?: number | null;
  output_url?: string | null;
  error_message?: string | null;
}

export interface ExportModalProps {
  isOpen: boolean;
  onClose: () => void;
  timelineId?: string;
  projectId?: string;
  onExport?: (presetId: string) => Promise<string | void>;
  isLoading?: boolean;
}

export const ExportModal: React.FC<ExportModalProps> = ({
  isOpen,
  onClose,
  timelineId = '',
  projectId = '',
  onExport,
  isLoading: propLoading = false,
}) => {
  const [selectedPreset, setSelectedPreset] = useState<string>('youtube_1080p');
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [status, setStatus] = useState<'idle' | 'starting' | 'rendering' | 'completed' | 'failed' | 'cancelled'>('idle');
  const [progress, setProgress] = useState<number>(0);
  const [currentFrame, setCurrentFrame] = useState<number | null>(null);
  const [estimatedRemaining, setEstimatedRemaining] = useState<number | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [isCancelling, setIsCancelling] = useState(false);

  const modalRef = useFocusTrap(isOpen);
  const eventSourceRef = useRef<EventSource | null>(null);
  const pollTimerRef = useRef<NodeJS.Timeout | null>(null);
  const pollFailuresRef = useRef(0);
  const pollStartedRef = useRef(0);
  const startCancelledRef = useRef(false);
  const [downloading, setDownloading] = useState(false);

  // 7. Cleanup EventSource & poll timers on modal close or unmount
  const cleanupStream = useCallback(() => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  // Escape closes when idle; while rendering the Cancel button is the
  // explicit path so a stray keypress cannot abandon a running job's UI.
  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && status !== 'rendering') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [isOpen, status, onClose]);

  useEffect(() => {
    if (!isOpen) {
      cleanupStream();
      setStatus('idle');
      setProgress(0);
      setCurrentFrame(null);
      setEstimatedRemaining(null);
      setErrorMessage(null);
      setActiveJobId(null);
      setIsCancelling(false);
    }
    return () => cleanupStream();
  }, [isOpen, cleanupStream]);

  const handleProgressUpdate = useCallback((data: ProgressStreamPayload) => {
    const rawStatus = (data.status || '').toLowerCase();
    const frac = data.progress != null
      ? data.progress
      : (data.progress_pct != null ? data.progress_pct / 100 : 0);

    setProgress(Math.min(1, Math.max(0, frac)));

    if (data.current_frame !== undefined) {
      setCurrentFrame(data.current_frame);
    }
    if (data.estimated_remaining !== undefined) {
      setEstimatedRemaining(data.estimated_remaining);
    }
    if (data.output_url) {
    }
    if (data.error_message) {
      setErrorMessage(data.error_message);
    }

    if (rawStatus === 'completed') {
      setStatus('completed');
      setProgress(1.0);
      cleanupStream();
    } else if (rawStatus === 'failed') {
      setStatus('failed');
      setErrorMessage(data.error_message || 'Rendering failed during processing.');
      cleanupStream();
    } else if (rawStatus === 'cancelled') {
      setStatus('cancelled');
      cleanupStream();
    } else {
      setStatus('rendering');
    }
  }, [cleanupStream]);

  // Fallback poller if EventSource is unavailable or errors
  const startFallbackPolling = useCallback((jobId: string) => {
    if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    pollFailuresRef.current = 0;
    pollStartedRef.current = Date.now();
    pollTimerRef.current = setInterval(async () => {
      // Bounded: 10 minutes or 5 consecutive failures -> honest error,
      // never an infinite "rendering" spinner.
      if (Date.now() - pollStartedRef.current > 10 * 60 * 1000) {
        cleanupStream();
        setStatus('failed');
        setErrorMessage('Render status 10 minute se confirm nahi hua — Jobs tab me check karo.');
        return;
      }
      try {
        const res = await renderingApi.getProgress(jobId);
        pollFailuresRef.current = 0;
        const data: ProgressStreamPayload = res.data || res;
        handleProgressUpdate(data);
      } catch (e) {
        pollFailuresRef.current += 1;
        if (pollFailuresRef.current >= 5) {
          cleanupStream();
          setStatus('failed');
          setErrorMessage(apiErrorMessage(e, 'Render status nahi mil raha — Jobs tab me check karo.'));
        }
      }
    }, 1500);
  }, [cleanupStream, handleProgressUpdate]);

  // 3. Connect SSE stream: new EventSource(`/api/v1/rendering/jobs/${jobId}/progress-stream`)
  const connectSSE = useCallback((jobId: string) => {
    cleanupStream();
    const streamUrl = renderingApi.progressStreamUrl(jobId);

    try {
      const es = new EventSource(streamUrl, { withCredentials: true });
      eventSourceRef.current = es;

      es.onmessage = (event) => {
        try {
          const data: ProgressStreamPayload = JSON.parse(event.data);
          handleProgressUpdate(data);
        } catch (err) {
          console.error('Failed to parse SSE payload:', err);
        }
      };

      es.onerror = (err) => {
        console.warn('SSE encountered an error, falling back to HTTP polling:', err);
        cleanupStream();
        startFallbackPolling(jobId);
      };
    } catch (err) {
      console.warn('Could not initialize EventSource, using fallback polling:', err);
      startFallbackPolling(jobId);
    }
  }, [cleanupStream, handleProgressUpdate, startFallbackPolling]);

  // 2. On Export click: POST /api/v1/rendering/jobs {timeline_id, preset_name}
  const handleStartExport = async () => {
    startCancelledRef.current = false;
    setStatus('starting');
    setErrorMessage(null);
    setProgress(0);
    setCurrentFrame(null);
    setEstimatedRemaining(null);

    try {
      let jobId: string | null = null;
      if (timelineId) {
        const res = await renderingApi.createJob(timelineId, selectedPreset);
        const data = res.data || res;
        jobId = data.job_id || data.render_job_id || (typeof data === 'string' ? data : null);
      }

      if (!jobId && onExport) {
        const customResult = await onExport(selectedPreset);
        if (typeof customResult === 'string' && customResult) {
          jobId = customResult;
        }
      }

      if (!jobId) {
        throw new Error('No job ID returned from render service.');
      }

      if (startCancelledRef.current) {
        // User cancelled while the job was being created: cancel the
        // job we just made instead of trapping them in the modal.
        try { await renderingApi.cancelJob(jobId); } catch { /* job may already be done */ }
        setStatus('cancelled');
        return;
      }
      setActiveJobId(jobId);
      setStatus('rendering');
      connectSSE(jobId);
    } catch (err: any) {
      console.error('Export job creation failed:', err);
      setStatus('failed');
      setErrorMessage(err?.response?.data?.detail || err?.message || 'Failed to start export job');
    }
  };

  // 4. Cancel button during render -> POST /api/v1/rendering/jobs/{jobId}/cancel
  const handleCancelRender = async () => {
    if (status === 'starting' && !activeJobId) {
      startCancelledRef.current = true;
      setStatus('cancelled');
      return;
    }
    if (!activeJobId) return;
    setIsCancelling(true);
    try {
      await renderingApi.cancelJob(activeJobId);
      cleanupStream();
      setStatus('cancelled');
    } catch (err: any) {
      setErrorMessage(apiErrorMessage(err, 'Failed to cancel job'));
    } finally {
      setIsCancelling(false);
    }
  };

  const handleRetry = () => {
    cleanupStream();
    setStatus('idle');
    setErrorMessage(null);
    setProgress(0);
    setActiveJobId(null);
  };

  if (!isOpen) return null;

  const isBusy = status === 'starting' || status === 'rendering' || propLoading;
  const progressPercent = Math.round(progress * 100);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="export-modal-title"
        className="bg-neutral-900 border border-neutral-800 rounded-xl max-w-xl w-full shadow-2xl overflow-hidden flex flex-col max-h-[90vh]"
      >
        {/* Header */}
        <div className="px-5 py-4 bg-neutral-950 border-b border-neutral-800 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <span aria-hidden="true" className="text-xl">🎬</span>
            <div>
              <h2 id="export-modal-title" className="text-sm font-semibold text-neutral-100">
                Export Timeline
              </h2>
              <p className="text-[11px] text-neutral-400">
                Select an optimized preset to encode and download your final cut.
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            disabled={status === 'rendering'}
            aria-label="Close export modal"
            className="p-1 text-neutral-400 hover:text-neutral-200 disabled:opacity-40 rounded hover:bg-neutral-800"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Modal Body */}
        <div className="p-5 overflow-y-auto flex-1 space-y-4">
          {/* Error Message */}
          {errorMessage && (
            <div role="alert" className="p-3 bg-red-950/40 border border-red-800 rounded-lg text-red-300 text-xs flex items-start gap-2.5">
              <AlertCircle className="w-4 h-4 text-red-400 flex-shrink-0 mt-0.5" />
              <div className="flex-1">
                <span className="font-semibold block">Export Error</span>
                <span>{errorMessage}</span>
              </div>
            </div>
          )}

          {/* 1. Preset Selector Cards (when idle / failed / cancelled) */}
          {(status === 'idle' || status === 'failed' || status === 'cancelled') && (
            <div className="space-y-3">
              <span className="text-xs font-semibold uppercase tracking-wider text-neutral-400 block">
                Choose Preset
              </span>
              <div className="grid grid-cols-2 gap-2.5">
                {EXPORT_PRESETS.map((preset) => {
                  const isSelected = selectedPreset === preset.id;
                  return (
                    <div
                      key={preset.id}
                      role="button"
                      tabIndex={0}
                      aria-pressed={isSelected}
                      aria-label={`${preset.name} preset`}
                      onClick={() => setSelectedPreset(preset.id)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          setSelectedPreset(preset.id);
                        }
                      }}
                      className={`
                        flex flex-col p-3 rounded-lg border text-left cursor-pointer transition-all select-none
                        ${isSelected
                          ? 'bg-blue-950/40 border-blue-500 shadow-[0_0_12px_rgba(59,130,246,0.25)] ring-1 ring-blue-500'
                          : 'bg-neutral-850 hover:bg-neutral-800 border-neutral-800 hover:border-neutral-700'}
                      `}
                    >
                      <div className="flex items-center justify-between mb-1.5">
                        <div className="flex items-center gap-2">
                          <span className="text-base font-bold text-neutral-200" title={preset.name}>
                            {preset.icon}
                          </span>
                          <span className="text-xs font-semibold text-neutral-100 truncate">
                            {preset.name}
                          </span>
                        </div>
                        {isSelected && (
                          <div className="w-4 h-4 rounded-full bg-blue-500 text-white flex items-center justify-center">
                            <Check className="w-3 h-3 stroke-[3]" />
                          </div>
                        )}
                      </div>
                      <p className="text-[11px] text-neutral-400 leading-tight mb-2 flex-1">
                        {preset.description}
                      </p>
                      <div className="flex items-center gap-2 mt-auto">
                        <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-neutral-800 text-neutral-300">
                          {preset.aspect}
                        </span>
                        <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-neutral-800 text-blue-400">
                          {preset.badge}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* 3. Progress Section with SSE Stream & Progress Bar */}
          {(status === 'starting' || status === 'rendering' || status === 'completed') && (
            <div className="p-6 bg-neutral-950/80 border border-neutral-800 rounded-xl flex flex-col items-center justify-center gap-4 text-center">
              {/* Header Icon / Status */}
              <div className="w-12 h-12 rounded-full flex items-center justify-center bg-neutral-800 border border-neutral-700">
                {status === 'completed' ? (
                  <Check className="w-6 h-6 text-emerald-400" />
                ) : (
                  <Loader2 className="w-6 h-6 animate-spin text-blue-400" />
                )}
              </div>

              <div>
                <h3 className="text-sm font-semibold text-neutral-100">
                  {status === 'completed'
                    ? 'Export Complete!'
                    : status === 'starting'
                    ? 'Initializing Render Job…'
                    : 'Rendering In Progress…'}
                </h3>
                <p className="text-xs text-neutral-400 mt-0.5">
                  {status === 'completed'
                    ? 'Your timeline has been fully rendered and is ready for download.'
                    : `Encoding with ${EXPORT_PRESETS.find(p => p.id === selectedPreset)?.name || selectedPreset}`}
                </p>
              </div>

              {/* Progress Bar Container */}
              <div className="w-full space-y-2 mt-2">
                <div className="flex items-center justify-between text-xs font-mono text-neutral-300">
                  <span className="font-semibold text-blue-400">{progressPercent}%</span>
                  <span>{progressPercent === 100 ? 'Finalized' : 'Encoding frames'}</span>
                </div>

                <div role="progressbar" aria-label="Export progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progressPercent} className="w-full bg-neutral-800 rounded-full h-3 overflow-hidden border border-neutral-700/60 p-0.5">
                  <div
                    className={`h-full rounded-full transition-all duration-300 ease-out ${
                      status === 'completed'
                        ? 'bg-emerald-500'
                        : 'bg-gradient-to-r from-blue-500 via-indigo-500 to-emerald-400'
                    }`}
                    style={{ width: `${progressPercent}%` }}
                  />
                </div>

                {/* Sub-bar metrics: Frame & Est. remaining */}
                <div className="flex items-center justify-between text-[11px] font-mono text-neutral-400 pt-1">
                  <span>
                    Frame: <strong className="text-neutral-200">{currentFrame ?? '0'}</strong>
                  </span>
                  <span>
                    Est. remaining:{' '}
                    <strong className="text-neutral-200">
                      {estimatedRemaining != null ? `${estimatedRemaining}s` : (status === 'completed' ? '0s' : 'Calculating…')}
                    </strong>
                  </span>
                </div>
              </div>

              {/* 5. Download Button on Completed */}
              {status === 'completed' && (
                <div className="pt-2 w-full flex justify-center">
                  <button
                    type="button"
                    disabled={downloading || !activeJobId || !projectId}
                    onClick={async () => {
                      if (!activeJobId || !projectId) return;
                      setDownloading(true); setErrorMessage(null);
                      try {
                        const resp = await renderingApi.downloadRender(projectId, activeJobId);
                        const ext = selectedPreset === 'podcast_audio' ? 'mp3' : 'mp4';
                        const url = URL.createObjectURL(resp.data);
                        const a = document.createElement('a');
                        a.href = url;
                        a.download = `render_${selectedPreset}.${ext}`;
                        a.click();
                        setTimeout(() => URL.revokeObjectURL(url), 5000);
                      } catch (err) {
                        setErrorMessage(apiErrorMessage(err, 'Download nahi hua — Jobs tab se try karo.'));
                      } finally { setDownloading(false); }
                    }}
                    className="flex items-center justify-center gap-2 w-full py-2.5 px-4 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-medium text-xs rounded-lg transition-colors shadow-lg shadow-emerald-950"
                  >
                    <Download className="w-4 h-4" />
                    <span>{downloading ? 'Download ho raha hai…' : 'Download Rendered Video'}</span>
                  </button>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="px-5 py-3.5 bg-neutral-950 border-t border-neutral-800 flex items-center justify-between">
          <div className="text-[11px] font-mono text-neutral-400">
            {activeJobId ? `Job ID: ${activeJobId.slice(0, 8)}` : 'Preset selected'}
          </div>

          <div className="flex items-center gap-2">
            {/* Cancel Button during Render */}
            {(status === 'starting' || status === 'rendering') && (
              <button
                onClick={handleCancelRender}
                disabled={isCancelling}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-neutral-800 hover:bg-red-950/40 hover:text-red-400 hover:border-red-800 border border-neutral-700 text-neutral-300 rounded text-xs font-medium transition-colors"
              >
                <Ban className="w-3.5 h-3.5" />
                <span>{isCancelling ? 'Cancelling…' : 'Cancel Render'}</span>
              </button>
            )}

            {/* Retry Button on Failed / Cancelled */}
            {(status === 'failed' || status === 'cancelled') && (
              <button
                onClick={handleRetry}
                className="px-3 py-1.5 bg-neutral-800 hover:bg-neutral-700 border border-neutral-700 text-neutral-200 rounded text-xs font-medium transition-colors"
              >
                Choose Another Preset
              </button>
            )}

            {/* Close Button */}
            {!isBusy && (
              <button
                onClick={onClose}
                className="px-3 py-1.5 bg-neutral-800 hover:bg-neutral-700 text-neutral-300 rounded text-xs font-medium transition-colors"
              >
                {status === 'completed' ? 'Done' : 'Close'}
              </button>
            )}

            {/* Start Export Button (when idle) */}
            {status === 'idle' && (
              <button
                onClick={handleStartExport}
                disabled={!selectedPreset}
                className="flex items-center gap-1.5 px-4 py-1.5 bg-blue-600 hover:bg-blue-500 disabled:opacity-40 text-white rounded text-xs font-medium transition-colors shadow-sm"
              >
                <span>Start Export</span>
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
