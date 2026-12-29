'use client';
import { useState } from 'react';
import { errorMessage, voiceDubbingApi } from '@/lib/api';
import { UtilityDownload } from '@/components/UtilityDownload';

export function VoiceDubbingPanel({
  mediaId,
  videoPath,
  audioOptions = [],
}: {
  mediaId?: string;
  videoPath?: string;
  audioOptions?: { id: string; label: string }[];
}) {
  const [vp, setVp] = useState(videoPath ?? '');
  const [audioMediaId, setAudioMediaId] = useState('');
  const [ap, setAp] = useState('');
  const [keepVol, setKeepVol] = useState(0.0);
  const [newVol, setNewVol] = useState(1.0);
  const [result, setResult] = useState<Record<string, string | null>>({}); // download urls
  const [loading, setLoading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const hasVideo = Boolean(mediaId || vp.trim());
  const hasAudio = Boolean(audioMediaId || ap.trim());

  async function run(label: string, fn: () => Promise<{ output_path: string; download_url?: string; status: string }>) {
    setLoading(label);
    setError(null);
    try {
      const r = await fn();
      setResult(prev => ({ ...prev, [label]: r?.download_url ?? null }));
      if (!r?.download_url) setError('Output bana lekin download link nahi mila — dobara try karo.');
    } catch (e: any) {
      setError(errorMessage(e, 'Dubbing fail hua'));
    } finally {
      setLoading(null);
    }
  }

  return (
    <div className="p-4 space-y-4 text-sm">
      <h3 className="font-semibold text-base">Voice Dubbing</h3>
      {error && <p className="text-red-400 text-xs">{error}</p>}

      {mediaId ? (
        <p className="text-xs text-emerald-400 truncate">Using selected asset: {videoPath || mediaId}</p>
      ) : (
        <div className="space-y-1">
          <label className="text-xs text-gray-400">Video Path</label>
          <input aria-label="Video Path"
            value={vp}
            onChange={e => setVp(e.target.value)}
            placeholder="media_storage/video.mp4"
            className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1.5 text-xs"
          />
        </div>
      )}

      <div className="space-y-1 border border-gray-700 rounded p-2">
        <p className="text-xs font-medium text-gray-300">Extract Audio</p>
        <button
          onClick={() =>
            run('extract', () =>
              voiceDubbingApi.extract({
                media_id: mediaId || undefined,
                video_path: !mediaId ? vp : undefined,
              })
            )
          }
          disabled={!!loading || !hasVideo}
          className="w-full py-1.5 rounded bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-xs font-medium"
        >
          {loading === 'extract' ? 'Extracting…' : 'Extract Audio Track'}
        </button>
        {result.extract && <UtilityDownload downloadUrl={result.extract} />}
      </div>

      <div className="space-y-1 border border-gray-700 rounded p-2">
        <p className="text-xs font-medium text-gray-300">Mute Video</p>
        <button
          onClick={() =>
            run('mute', () =>
              voiceDubbingApi.mute({
                media_id: mediaId || undefined,
                video_path: !mediaId ? vp : undefined,
              })
            )
          }
          disabled={!!loading || !hasVideo}
          className="w-full py-1.5 rounded bg-gray-600 hover:bg-gray-500 disabled:opacity-50 text-xs font-medium"
        >
          {loading === 'mute' ? 'Muting…' : 'Remove Audio'}
        </button>
        {result.mute && <UtilityDownload downloadUrl={result.mute} />}
      </div>

      <div className="space-y-2 border border-gray-700 rounded p-2">
        <p className="text-xs font-medium text-gray-300">Replace Audio</p>
        {audioOptions.length > 0 && (
          <select
            aria-label="Replacement audio asset" value={audioMediaId}
            onChange={e => setAudioMediaId(e.target.value)}
            className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs"
          >
            <option value="">Select uploaded audio asset…</option>
            {audioOptions.map(a => (
              <option key={a.id} value={a.id}>{a.label}</option>
            ))}
          </select>
        )}
        <div className="space-y-1">
          <label className="text-xs text-gray-400">Or Audio File Path</label>
          <input aria-label="Or Audio File Path"
            value={ap}
            onChange={e => setAp(e.target.value)}
            placeholder="media_storage/voiceover.wav"
            className="w-full bg-gray-800 border border-gray-600 rounded px-2 py-1 text-xs"
          />
        </div>
        <div className="flex gap-3">
          <div className="flex-1">
            <label className="text-xs text-gray-400">Original: {keepVol.toFixed(1)}</label>
            <input aria-label="Original audio volume"
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={keepVol}
              onChange={e => setKeepVol(Number(e.target.value))}
              className="w-full accent-blue-500"
            />
          </div>
          <div className="flex-1">
            <label className="text-xs text-gray-400">New Audio: {newVol.toFixed(1)}</label>
            <input aria-label="New audio volume"
              type="range"
              min={0}
              max={5}
              step={0.1}
              value={newVol}
              onChange={e => setNewVol(Number(e.target.value))}
              className="w-full accent-green-500"
            />
          </div>
        </div>
        <button
          onClick={() =>
            run('replace', () =>
              voiceDubbingApi.replace({
                media_id: mediaId || undefined,
                video_path: !mediaId ? vp : undefined,
                audio_media_id: audioMediaId || undefined,
                audio_path: ap || undefined,
                keep_original_volume: keepVol,
                new_audio_volume: newVol,
              })
            )
          }
          disabled={!!loading || !hasVideo || !hasAudio}
          className="w-full py-1.5 rounded bg-green-700 hover:bg-green-600 disabled:opacity-50 text-xs font-medium"
        >
          {loading === 'replace' ? 'Processing…' : 'Replace Audio'}
        </button>
        {result.replace && <UtilityDownload downloadUrl={result.replace} />}
      </div>
    </div>
  );
}
