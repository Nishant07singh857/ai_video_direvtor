'use client';
import { useState } from 'react';
import { apiAbsoluteUrl, errorMessage, thumbnailApi } from '@/lib/api';
import { UtilityDownload } from '@/components/UtilityDownload';

export function ThumbnailPanel({ mediaId, filePath }: { mediaId?: string; filePath?: string }) {
  const [frames, setFrames] = useState<any[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [overlayText, setOverlayText] = useState('');
  const [downloadUrl, setDownloadUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const hasSource = Boolean(mediaId || filePath);

  async function findBestFrames() {
    if (!hasSource) {
      setError('No media file selected');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const r = await thumbnailApi.bestFrames({
        media_id: mediaId || undefined,
        video_path: !mediaId ? filePath : undefined,
        count: 6,
      });
      setFrames(r?.frames ?? []);
    } catch (e: any) {
      setError(errorMessage(e, 'Thumbnail fail hua'));
    } finally {
      setLoading(false);
    }
  }

  async function addOverlay() {
    if (!selected || !overlayText.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const r = await thumbnailApi.addTextOverlay(selected, overlayText.trim());
      setDownloadUrl(r?.download_url ?? null);
    } catch (e: any) {
      setError(errorMessage(e, 'Thumbnail fail hua'));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Thumbnail Generator</h3>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <button
        onClick={findBestFrames}
        disabled={loading || !hasSource}
        className="w-full py-1.5 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-medium"
      >
        {loading ? 'Analyzing…' : 'Find Best Frames'}
      </button>

      {!hasSource && <p className="text-yellow-500 text-xs">Select a media asset to generate thumbnails.</p>}

      {frames.length > 0 && (
        <div className="space-y-2">
          <p className="text-xs text-gray-400">Click a frame to select it:</p>
          <div className="grid grid-cols-2 gap-2">
            {frames.map((f, i) => {
              const path = f.path ?? f.output_path ?? f.frame_path;
              return (
                <button
                  type="button"
                  key={i}
                  aria-pressed={selected === path}
                  aria-label={`Frame ${i + 1} chuno`}
                  onClick={() => setSelected(path)}
                  className={`rounded border-2 p-1 text-left text-xs ${
                    selected === path ? 'border-blue-500' : 'border-gray-700 hover:border-gray-500'
                  }`}
                >
                  {f.download_url ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={apiAbsoluteUrl(f.download_url)} alt={`Frame ${i + 1}`}
                      className="mb-1 aspect-video w-full rounded object-cover" loading="lazy" />
                  ) : (
                    <p className="text-gray-300">Frame {i + 1} (preview nahi mila)</p>
                  )}
                  {f.score !== undefined && <p className="text-green-400">Score: {f.score?.toFixed(2)}</p>}
                  {f.timestamp !== undefined && <p className="text-gray-400">t={f.timestamp?.toFixed(1)}s</p>}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {selected && frames.find(f => (f.path ?? f.output_path) === selected)?.download_url && (
        <UtilityDownload
          downloadUrl={frames.find(f => (f.path ?? f.output_path) === selected).download_url}
          label="Chuna frame download karo" />
      )}
      {selected && (
        <div className="space-y-2 border-t border-gray-700 pt-3">
          <p className="text-xs font-medium text-gray-300">Add Text Overlay</p>
          <input
            value={overlayText}
            onChange={e => setOverlayText(e.target.value)}
            aria-label="Thumbnail title text" placeholder="Thumbnail title text…"
            className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs"
          />
          <button
            onClick={addOverlay}
            disabled={loading || !overlayText.trim()}
            className="w-full py-1.5 rounded bg-green-700 hover:bg-green-600 disabled:opacity-50 text-xs font-medium"
          >
            {loading ? 'Processing…' : 'Add Text'}
          </button>
          {downloadUrl && <UtilityDownload downloadUrl={downloadUrl} label="Thumbnail download karo" />}
        </div>
      )}
    </div>
  );
}
