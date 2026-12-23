'use client';
import { useState } from 'react';
import { motionTrackingApi } from '@/lib/api';

export function MotionTrackingPanel({ mediaId, filePath }: { mediaId?: string; filePath?: string }) {
  const [regions, setRegions] = useState<any[]>([]);
  const [intensity, setIntensity] = useState<any>(null);
  const [crop, setCrop] = useState<any>(null);
  const [stabilizeFilters, setStabilizeFilters] = useState<any>(null);
  const [shakiness, setShakiness] = useState(5);
  const [smoothing, setSmoothing] = useState(10);
  const [loading, setLoading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const hasMedia = Boolean(mediaId || filePath);
  const mediaReq = {
    media_id: mediaId || undefined,
    file_path: !mediaId ? filePath : undefined,
  };

  async function run(label: string, fn: () => Promise<void>, requireMedia = true) {
    if (requireMedia && !hasMedia) {
      setError('Select a media asset first');
      return;
    }
    setLoading(label);
    setError(null);
    try {
      await fn();
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e.message);
    } finally {
      setLoading(null);
    }
  }

  const classColor = (c: string) =>
    c === 'high_motion' ? 'text-red-400' : c === 'medium_motion' ? 'text-yellow-400' : 'text-green-400';

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Motion Tracking</h3>
      {!hasMedia && <p className="text-yellow-500 text-xs">Select a media asset first.</p>}
      {error && <p className="text-red-400 text-xs">{error}</p>}

      <div className="space-y-2">
        <button
          onClick={() =>
            run('detect', async () => {
              const r = await motionTrackingApi.detect({ ...mediaReq, sensitivity: 0.1 });
              setRegions(r?.motion_regions ?? []);
            })
          }
          disabled={!!loading || !hasMedia}
          className="w-full py-1.5 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-medium"
        >
          {loading === 'detect' ? 'Detecting…' : 'Detect Motion Regions'}
        </button>
        {regions.length > 0 && (
          <div className="max-h-28 overflow-y-auto space-y-0.5">
            {regions.map((r, i) => (
              <div key={i} className="flex justify-between text-xs bg-gray-800 px-2 py-0.5 rounded">
                <span>{r.time?.toFixed(2)}s</span>
                <span className="text-blue-400">score: {r.motion_score?.toFixed(3)}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="space-y-2">
        <button
          onClick={() =>
            run('intensity', async () => {
              const r = await motionTrackingApi.intensity(mediaReq);
              setIntensity(r);
            })
          }
          disabled={!!loading || !hasMedia}
          className="w-full py-1.5 rounded bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-xs font-medium"
        >
          {loading === 'intensity' ? 'Analyzing…' : 'Analyze Motion Intensity'}
        </button>
        {intensity && (
          <div className="bg-gray-800 rounded p-2 text-xs space-y-1">
            <div className="flex justify-between">
              <span>Motion Ratio</span>
              <span>{((intensity.motion_ratio ?? 0) * 100).toFixed(1)}%</span>
            </div>
            <div className="flex justify-between">
              <span>Classification</span>
              <span className={classColor(intensity.classification)}>{intensity.classification}</span>
            </div>
            <div className="flex justify-between">
              <span>Total Frames</span>
              <span>{intensity.total_frames}</span>
            </div>
          </div>
        )}
      </div>

      <div className="space-y-2">
        <button
          onClick={() =>
            run('crop', async () => {
              const r = await motionTrackingApi.cropTrack(mediaReq);
              setCrop(r?.crop);
            })
          }
          disabled={!!loading || !hasMedia}
          className="w-full py-1.5 rounded bg-green-700 hover:bg-green-600 disabled:opacity-50 text-xs font-medium"
        >
          {loading === 'crop' ? 'Tracking…' : 'Track Content Crop'}
        </button>
        {crop && (
          <div className="bg-gray-800 rounded p-2 text-xs font-mono">
            crop={crop.w}:{crop.h}:{crop.x}:{crop.y}
          </div>
        )}
      </div>

      <div className="space-y-2 border-t border-gray-700 pt-3">
        <p className="text-xs font-medium text-gray-300">Stabilization</p>
        <div className="flex gap-3">
          <div className="flex-1">
            <label className="text-xs text-gray-400">Shakiness: {shakiness}</label>
            <input aria-label="Shakiness"
              type="range"
              min={1}
              max={10}
              value={shakiness}
              onChange={e => setShakiness(Number(e.target.value))}
              className="w-full accent-blue-500"
            />
          </div>
          <div className="flex-1">
            <label className="text-xs text-gray-400">Smoothing: {smoothing}</label>
            <input aria-label="Smoothing"
              type="range"
              min={1}
              max={30}
              value={smoothing}
              onChange={e => setSmoothing(Number(e.target.value))}
              className="w-full accent-blue-500"
            />
          </div>
        </div>
        <button
          onClick={() =>
            run(
              'stab',
              async () => {
                const r = await motionTrackingApi.stabilizeFilter(shakiness, 15, smoothing);
                setStabilizeFilters(r);
              },
              false
            )
          }
          disabled={!!loading}
          className="w-full py-1.5 rounded bg-orange-600 hover:bg-orange-700 disabled:opacity-50 text-xs font-medium"
        >
          {loading === 'stab' ? 'Building…' : 'Get Stabilize Filters'}
        </button>
        {stabilizeFilters && (
          <div className="space-y-1 text-xs">
            <p className="text-gray-400">Pass 1 (analysis):</p>
            <pre className="bg-gray-900 rounded p-1.5 text-green-400 text-xs whitespace-pre-wrap break-all">
              {stabilizeFilters.analysis_filter}
            </pre>
            <p className="text-gray-400">Pass 2 (transform):</p>
            <pre className="bg-gray-900 rounded p-1.5 text-green-400 text-xs whitespace-pre-wrap break-all">
              {stabilizeFilters.transform_filter}
            </pre>
          </div>
        )}
      </div>
    </div>
  );
}
