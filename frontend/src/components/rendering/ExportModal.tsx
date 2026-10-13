'use client';

import { useState, useEffect, useRef, useCallback } from 'react';
import { X, Check, Download, Youtube, Instagram, Twitter, Music, Film, Smartphone } from 'lucide-react';
import { Button } from '@/components/Button';
import { renderingApi } from '@/lib/api';
import { RenderPreset, RenderPresetPlatform } from '@/types';
import { cn } from '@/lib/utils';
import { useFocusTrap } from '@/lib/useFocusTrap';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface ProgressData {
  job_id: string;
  status: string;
  progress: number;       // 0.0–1.0
  progress_pct: number;   // 0–100
  current_frame: number | null;
  fps: number;
  estimated_remaining: number | null;
  error_message: string | null;
}

interface ExportModalProps {
  isOpen: boolean;
  onClose: () => void;
  /** Called when user clicks Start Export — receives the selected presetId */
  onExport: (presetId: string) => Promise<string | void>;
  projectId?: string;
  isLoading?: boolean;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const PLATFORM_ICONS: Record<string, React.ReactNode> = {
  youtube: <Youtube className="h-5 w-5 text-red-500" />,
  instagram: <Instagram className="h-5 w-5 text-pink-500" />,
  shorts: <Smartphone className="h-5 w-5 text-green-500" />,
  reels: <Smartphone className="h-5 w-5 text-purple-500" />,
  generic: <Film className="h-5 w-5 text-blue-400" />,
  custom: <Film className="h-5 w-5 text-gray-400" />,
  tiktok: <Music className="h-5 w-5 text-teal-400" />,
  twitter: <Twitter className="h-5 w-5 text-sky-400" />,
};

function getPlatformLabel(platform: RenderPresetPlatform | string): string {
  switch (platform) {
    case 'youtube':   return 'YouTube';
    case 'instagram': return 'Instagram';
    case 'shorts':    return 'Shorts/Reels';
    case 'reels':     return 'Reels';
    case 'generic':   return 'Generic';
    case 'custom':    return 'Custom';
    default:          return platform;
  }
}

function getPlatformColor(platform: RenderPresetPlatform | string): string {
  switch (platform) {
    case 'youtube':   return 'bg-red-100 text-red-700';
    case 'instagram': return 'bg-pink-100 text-pink-700';
    case 'shorts':    return 'bg-green-100 text-green-700';
    case 'reels':     return 'bg-purple-100 text-purple-700';
    case 'generic':   return 'bg-blue-100 text-blue-700';
    case 'custom':    return 'bg-gray-100 text-gray-700';
    default:          return 'bg-gray-100 text-gray-700';
  }
}

function formatSeconds(secs: number): string {
  if (secs < 60) return `${Math.round(secs)}s`;
  const m = Math.floor(secs / 60);
  const s = Math.round(secs % 60);
  return `${m}m ${s}s`;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function ExportModal({ isOpen, onClose, onExport, projectId, isLoading }: ExportModalProps) {
  const [presets, setPresets] = useState<RenderPreset[]>([]);
  const [selectedPresetId, setSelectedPresetId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);

  // Progress state
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [progress, setProgress] = useState<ProgressData | null>(null);
  const pollRef = useRef<NodeJS.Timeout | null>(null);

  const modalRef = useFocusTrap(isOpen);

  // ------------------------------------------------------------------
  // Load presets
  // ------------------------------------------------------------------
  useEffect(() => {
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !exporting) onClose();
    };
    if (isOpen) {
      document.addEventListener('keydown', handleEscape);
      loadPresets().catch(console.error);
    }
    return () => document.removeEventListener('keydown', handleEscape);
  }, [isOpen, onClose, exporting]);

  const loadPresets = async () => {
    try {
      const response = await renderingApi.listRenderPresets();
      setPresets(response.data.presets);
      const defaultPreset = response.data.presets.find((p: RenderPreset) => p.is_default);
      if (defaultPreset) {
        setSelectedPresetId(defaultPreset.id);
      } else if (response.data.presets.length > 0) {
        setSelectedPresetId(response.data.presets[0].id);
      }
    } catch (err) {
      console.error('Failed to load presets:', err);
      setError('Failed to load export presets');
    }
  };

  // ------------------------------------------------------------------
  // Progress polling (every 2 seconds while running)
  // ------------------------------------------------------------------
  const stopPolling = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  const startPolling = useCallback((jobId: string) => {
    stopPolling();
    pollRef.current = setInterval(async () => {
      try {
        const res = await renderingApi.getJobProgress(jobId);
        const data: ProgressData = res.data;
        setProgress(data);

        // Stop polling when job finishes
        if (['completed', 'failed', 'cancelled'].includes(data.status)) {
          stopPolling();
        }
      } catch (err) {
        console.error('Progress poll failed:', err);
      }
    }, 2000);
  }, [stopPolling]);

  // Clean up on unmount
  useEffect(() => () => stopPolling(), [stopPolling]);

  // ------------------------------------------------------------------
  // Download helper
  // ------------------------------------------------------------------
  const handleDownload = useCallback(async () => {
    if (!activeJobId || !projectId) return;
    try {
      const res = await renderingApi.downloadRender(projectId, activeJobId);
      const url = URL.createObjectURL(new Blob([res.data as BlobPart]));
      const a = document.createElement('a');
      a.href = url;
      a.download = `export_${activeJobId}.mp4`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError('Download failed. Please try again.');
    }
  }, [activeJobId, projectId]);

  // ------------------------------------------------------------------
  // Start export
  // ------------------------------------------------------------------
  const handleExport = useCallback(async () => {
    if (!selectedPresetId) return;
    setError(null);
    setExporting(true);
    setProgress(null);

    try {
      const result = await onExport(selectedPresetId);
      // If onExport returns a job_id string, start polling
      if (typeof result === 'string' && result) {
        setActiveJobId(result);
        startPolling(result);
      }
    } catch (err: any) {
      setError(err?.response?.data?.detail || 'Export failed. Please try again.');
      setExporting(false);
    }
  }, [selectedPresetId, onExport, startPolling]);

  // Stop "exporting" spinner once job completes/fails
  useEffect(() => {
    if (progress && ['completed', 'failed', 'cancelled'].includes(progress.status)) {
      setExporting(false);
    }
  }, [progress]);

  if (!isOpen) return null;

  const isComplete = progress?.status === 'completed';
  const isFailed = progress?.status === 'failed';
  const isRunning = exporting || progress?.status === 'running';

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50"
      onClick={!isRunning ? onClose : undefined}
    >
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="export-modal-title"
        className="bg-white rounded-lg shadow-xl max-w-lg w-full mx-4 max-h-[90vh] overflow-hidden flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between p-4 border-b">
          <h3 id="export-modal-title" className="text-lg font-semibold">
            Export Settings
          </h3>
          <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close modal" disabled={isRunning}>
            <X className="h-5 w-5" aria-hidden="true" />
          </Button>
        </div>

        {/* Preset List — only when not exporting */}
        {!isRunning && !isComplete && !isFailed && (
          <div className="p-4 space-y-2 overflow-y-auto flex-1">
            {error && (
              <div className="p-3 bg-red-50 border border-red-200 rounded-lg text-red-700 text-sm">
                {error}
              </div>
            )}

            <div className="space-y-2">
              {presets.map((preset) => (
                <label
                  key={preset.id}
                  className={cn(
                    'flex items-center gap-3 p-3 border rounded-lg cursor-pointer transition-colors',
                    selectedPresetId === preset.id
                      ? 'border-primary-500 bg-primary-50'
                      : 'border-gray-200 hover:border-gray-300'
                  )}
                >
                  <input
                    type="radio"
                    name="export-preset"
                    value={preset.id}
                    checked={selectedPresetId === preset.id}
                    onChange={() => setSelectedPresetId(preset.id)}
                    className="text-primary-600 focus:ring-primary-500"
                  />

                  {/* Platform icon */}
                  <span className="flex-shrink-0">
                    {PLATFORM_ICONS[preset.platform] ?? PLATFORM_ICONS['generic']}
                  </span>

                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-medium truncate">{preset.name}</span>
                      <span className={cn('px-1.5 py-0.5 text-xs rounded', getPlatformColor(preset.platform))}>
                        {getPlatformLabel(preset.platform)}
                      </span>
                      {preset.is_default && (
                        <span className="px-1.5 py-0.5 text-xs bg-primary-100 text-primary-700 rounded">
                          Default
                        </span>
                      )}
                    </div>
                    <div className="text-sm text-gray-500 mt-1">
                      {preset.width && preset.height
                        ? `${preset.width}×${preset.height} @ ${preset.fps}fps • CRF ${preset.crf} • ${preset.video_codec} / ${preset.audio_codec}`
                        : `Audio only • ${preset.audio_codec} ${preset.audio_bitrate}`}
                    </div>
                  </div>
                  {selectedPresetId === preset.id && (
                    <Check className="h-5 w-5 text-primary-600" />
                  )}
                </label>
              ))}
            </div>

            {presets.length === 0 && (
              <div className="text-center py-8 text-gray-500">No export presets available</div>
            )}
          </div>
        )}

        {/* Progress section — shown during + after export */}
        {(isRunning || isComplete || isFailed) && (
          <div className="p-6 flex-1 flex flex-col items-center justify-center gap-4">
            {/* Status icon */}
            <div className="text-4xl">
              {isComplete ? '✅' : isFailed ? '❌' : '⏳'}
            </div>

            <p className="font-semibold text-lg text-gray-800">
              {isComplete
                ? 'Export Complete!'
                : isFailed
                ? 'Export Failed'
                : 'Exporting…'}
            </p>

            {/* Progress bar */}
            <div className="w-full">
              <div className="flex justify-between text-sm text-gray-500 mb-1">
                <span>{progress ? `${progress.progress_pct}%` : '0%'}</span>
                {progress?.estimated_remaining != null && !isComplete && !isFailed && (
                  <span>~{formatSeconds(progress.estimated_remaining)} remaining</span>
                )}
              </div>
              <div className="w-full bg-gray-200 rounded-full h-3 overflow-hidden">
                <div
                  className={cn(
                    'h-3 rounded-full transition-all duration-500',
                    isComplete ? 'bg-green-500' : isFailed ? 'bg-red-500' : 'bg-blue-500'
                  )}
                  style={{ width: `${progress?.progress_pct ?? (isRunning ? 5 : 0)}%` }}
                />
              </div>
            </div>

            {/* Detailed stats */}
            {progress && !isComplete && !isFailed && (
              <div className="grid grid-cols-2 gap-3 text-sm text-gray-600 w-full">
                {progress.current_frame != null && (
                  <div className="bg-gray-50 rounded p-2">
                    <div className="text-xs text-gray-400 uppercase">Frame</div>
                    <div className="font-mono font-semibold">{progress.current_frame}</div>
                  </div>
                )}
                <div className="bg-gray-50 rounded p-2">
                  <div className="text-xs text-gray-400 uppercase">FPS</div>
                  <div className="font-mono font-semibold">{progress.fps}</div>
                </div>
              </div>
            )}

            {isFailed && progress?.error_message && (
              <div className="w-full p-3 bg-red-50 border border-red-200 rounded text-red-700 text-sm">
                {progress.error_message}
              </div>
            )}

            {/* Download button — appears on completion */}
            {isComplete && (
              <Button
                onClick={handleDownload}
                className="flex items-center gap-2"
              >
                <Download className="h-4 w-4" />
                Download Video
              </Button>
            )}
          </div>
        )}

        {/* Footer */}
        <div className="p-4 border-t flex gap-2 justify-end">
          <Button
            variant="outline"
            onClick={onClose}
            disabled={isRunning}
          >
            {isComplete || isFailed ? 'Close' : 'Cancel'}
          </Button>

          {!isRunning && !isComplete && !isFailed && (
            <Button
              onClick={handleExport}
              disabled={isLoading || !selectedPresetId}
            >
              {isLoading ? (
                <>
                  <span className="animate-spin mr-1">⏳</span> Exporting…
                </>
              ) : (
                'Start Export'
              )}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
