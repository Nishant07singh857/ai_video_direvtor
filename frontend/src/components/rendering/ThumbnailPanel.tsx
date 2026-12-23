'use client';
import { useState } from 'react';
import { thumbnailApi } from '@/lib/api';

export function ThumbnailPanel({ mediaId, filePath }: { mediaId?: string; filePath?: string }) {
  const [frames, setFrames] = useState<any[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [overlayText, setOverlayText] = useState('');
  const [outputPath, setOutputPath] = useState<string | null>(null);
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
      setError(e?.response?.data?.detail ?? e.message);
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
      setOutputPath(r?.output_path ?? null);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e.message);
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
                <div
                  key={i}
                  onClick={() => setSelected(path)}
                  className={`cursor-pointer rounded border-2 p-1 text-xs ${
                    selected === path ? 'border-blue-500' : 'border-gray-700 hover:border-gray-500'
                  }`}
                >
                  <p className="text-gray-300 truncate">{path ?? `Frame ${i + 1}`}</p>
                  {f.score !== undefined && <p className="text-green-400">Score: {f.score?.toFixed(2)}</p>}
                  {f.timestamp !== undefined && <p className="text-gray-400">t={f.timestamp?.toFixed(1)}s</p>}
                </div>
              );
            })}
          </div>
        </div>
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
          {outputPath && <p className="text-green-400 text-xs truncate">✓ {outputPath}</p>}
        </div>
      )}
    </div>
  );
}
