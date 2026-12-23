'use client';

import React, { useState } from 'react';
import {
  Scissors,
  VolumeX,
  Clapperboard,
  Check,
  X,
  Play,
  Loader2,
  AlertCircle,
  Sliders,
  Sparkles,
  RefreshCw,
  CheckCircle2,
} from 'lucide-react';
import { analyzeSmartCuts, timelineApi } from '@/lib/api';
import { useTimelineStore } from '@/store/timelineStore';
import { ClipData } from '@/components/timeline/Clip';

export interface SilenceRegion {
  start: number;
  end: number;
  duration: number;
}

export interface SceneChange {
  time: number;
  score: number;
}

export interface SmartCutPanelProps {
  projectId?: string;
  timelineId?: string;
  selectedMediaId?: string;
  selectedClipId?: string | null;
  onSeek?: (timestamp: number) => void;
  onTimelineRefresh?: () => void;
  className?: string;
}

export const SmartCutPanel: React.FC<SmartCutPanelProps> = ({
  projectId,
  timelineId,
  selectedMediaId,
  selectedClipId,
  onSeek,
  onTimelineRefresh,
  className = '',
}) => {
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [isApplying, setIsApplying] = useState(false);
  const [hasAnalyzed, setHasAnalyzed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  // Results
  const [silenceRegions, setSilenceRegions] = useState<SilenceRegion[]>([]);
  const [sceneChanges, setSceneChanges] = useState<SceneChange[]>([]);
  const [suggestedCutTimes, setSuggestedCutTimes] = useState<number[]>([]);

  // Config parameters
  const [noiseDb, setNoiseDb] = useState(-40);
  const [silenceMinDuration, setSilenceMinDuration] = useState(0.5);
  const [sceneThreshold, setSceneThreshold] = useState(0.3);
  const [showSettings, setShowSettings] = useState(false);

  // 1. Analyze button calls analyzeSmartCuts(selectedMediaId)
  const handleAnalyze = async () => {
    if (!selectedMediaId) {
      setError('Please select a media file in the Media Bin to analyze.');
      return;
    }

    setIsAnalyzing(true);
    setError(null);
    setSuccessMessage(null);

    try {
      const data = await analyzeSmartCuts(selectedMediaId, {
        noiseDb,
        silenceMinDuration,
        sceneThreshold,
      });

      setSilenceRegions(data.silence_regions || []);
      setSceneChanges(data.scene_changes || []);
      setSuggestedCutTimes(data.suggested_cut_times || []);
      setHasAnalyzed(true);
    } catch (err: any) {
      console.error('Smart cut analysis failed:', err);
      const msg = err.response?.data?.detail || err.message || 'Smart Cut analysis failed.';
      setError(msg);
    } finally {
      setIsAnalyzing(false);
    }
  };

  // 2. Delete silence chip
  const handleDeleteSilenceRegion = (indexToDelete: number) => {
    setSilenceRegions((prev) => prev.filter((_, idx) => idx !== indexToDelete));
  };

  // 4. Apply All Cuts button creates timeline clips from suggested_cut_times
  const handleApplyAllCuts = async () => {
    if (!suggestedCutTimes || suggestedCutTimes.length === 0) {
      setError('No cut times available to apply.');
      return;
    }

    setIsApplying(true);
    setError(null);
    setSuccessMessage(null);

    try {
      const timelineStore = useTimelineStore.getState();
      const existingTracks = timelineStore.tracks;
      const targetTrack =
        existingTracks.find((t) => t.type === 'video') || existingTracks[0];
      const targetTrackId = targetTrack?.id || 'track-1';

      // Sort cuts and calculate segments
      const sortedCuts = Array.from(new Set([0, ...suggestedCutTimes])).sort((a, b) => a - b);
      let clipsCreated = 0;

      for (let i = 0; i < sortedCuts.length; i++) {
        const segStart = sortedCuts[i];
        const segEnd = sortedCuts[i + 1] !== undefined ? sortedCuts[i + 1] : segStart + 5.0;
        const duration = Math.max(0.5, segEnd - segStart);

        const newClip: ClipData = {
          id: `cut-${Date.now()}-${i}-${Math.random().toString(36).substring(2, 6)}`,
          name: `Cut ${i + 1}`,
          startTime: segStart,
          duration,
          mediaId: selectedMediaId,
          trackId: targetTrackId,
        };

        // Add to Zustand store
        await timelineStore.addClip(newClip, targetTrackId);

        // Also notify backend if timelineId exists
        if (timelineId) {
          try {
            await timelineApi.addClip(timelineId, {
              media_id: selectedMediaId || '',
              track_id: targetTrackId,
              timeline_start: segStart,
              duration,
              project_id: projectId,
            });
          } catch {
            // Local store addition already completed
          }
        }
        clipsCreated++;
      }

      setSuccessMessage(`Successfully applied ${clipsCreated} cut(s) to timeline!`);
      if (onTimelineRefresh) {
        await onTimelineRefresh();
      }
    } catch (err: any) {
      console.error('Failed to apply cuts:', err);
      const msg = err.response?.data?.detail || err.message || 'Failed to apply cuts to timeline.';
      setError(msg);
    } finally {
      setIsApplying(false);
    }
  };

  return (
    <div
      className={`bg-nle-panel border border-nle-border rounded-lg overflow-hidden flex flex-col text-white text-xs ${className}`}
    >
      {/* Panel Header */}
      <div className="flex items-center justify-between p-3 bg-nle-panelLight border-b border-nle-border select-none">
        <div className="flex items-center gap-2">
          <Scissors className="w-4 h-4 text-emerald-400" />
          <span className="font-semibold text-sm tracking-wide text-gray-200">Smart Cut</span>
          {hasAnalyzed && (
            <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-950/60 text-emerald-400 border border-emerald-700/60">
              {suggestedCutTimes.length} cuts
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => setShowSettings(!showSettings)}
          className={`p-1.5 rounded transition-colors ${
            showSettings ? 'bg-nle-border text-white' : 'text-gray-400 hover:text-white'
          }`}
          title="Threshold Settings"
        >
          <Sliders className="w-3.5 h-3.5" />
        </button>
      </div>

      <div className="p-3 flex flex-col gap-3">
        {/* Threshold Settings Drawer */}
        {showSettings && (
          <div className="p-2.5 rounded-lg bg-nle-bg border border-nle-border flex flex-col gap-2.5 text-[11px]">
            <div className="flex justify-between items-center text-gray-300 font-semibold">
              <span>Threshold Parameters</span>
              <button
                onClick={() => setShowSettings(false)}
                className="text-gray-400 hover:text-gray-300"
              >
                <X className="w-3 h-3" />
              </button>
            </div>
            <div>
              <div className="flex justify-between text-gray-400 mb-1">
                <span>Silence Noise Floor</span>
                <span className="font-mono text-gray-200">{noiseDb} dB</span>
              </div>
              <input
                type="range"
                min="-60"
                max="-20"
                step="1"
                aria-label="Silence noise floor (dB)" value={noiseDb}
                onChange={(e) => setNoiseDb(Number(e.target.value))}
                className="w-full h-1.5 bg-gray-700 rounded-lg appearance-none cursor-pointer accent-emerald-500"
              />
            </div>
            <div>
              <div className="flex justify-between text-gray-400 mb-1">
                <span>Silence Min Duration</span>
                <span className="font-mono text-gray-200">{silenceMinDuration}s</span>
              </div>
              <input
                type="range"
                min="0.2"
                max="2.0"
                step="0.1"
                aria-label="Silence minimum duration (seconds)" value={silenceMinDuration}
                onChange={(e) => setSilenceMinDuration(Number(e.target.value))}
                className="w-full h-1.5 bg-gray-700 rounded-lg appearance-none cursor-pointer accent-emerald-500"
              />
            </div>
            <div>
              <div className="flex justify-between text-gray-400 mb-1">
                <span>Scene Diff Threshold</span>
                <span className="font-mono text-gray-200">{sceneThreshold}</span>
              </div>
              <input
                type="range"
                min="0.1"
                max="0.8"
                step="0.05"
                aria-label="Scene difference threshold" value={sceneThreshold}
                onChange={(e) => setSceneThreshold(Number(e.target.value))}
                className="w-full h-1.5 bg-gray-700 rounded-lg appearance-none cursor-pointer accent-emerald-500"
              />
            </div>
          </div>
        )}

        {/* Action Toolbar */}
        <div className="flex items-center gap-2">
          {/* 1. Analyze Button */}
          <button
            onClick={handleAnalyze}
            disabled={isAnalyzing || isApplying}
            className="flex-1 py-1.5 px-3 bg-emerald-600 hover:bg-emerald-500 disabled:bg-nle-border disabled:text-gray-400 text-white font-medium rounded transition-colors flex items-center justify-center gap-1.5 shadow-sm shadow-emerald-950"
          >
            {isAnalyzing ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Scissors className="w-3.5 h-3.5" />
            )}
            <span>{hasAnalyzed ? 'Re-analyze' : 'Analyze'}</span>
          </button>

          {/* 4. Apply All Cuts Button */}
          {hasAnalyzed && suggestedCutTimes.length > 0 && (
            <button
              onClick={handleApplyAllCuts}
              disabled={isApplying || isAnalyzing}
              className="py-1.5 px-3 bg-blue-600 hover:bg-blue-500 disabled:bg-nle-border disabled:text-gray-400 text-white font-medium rounded transition-colors flex items-center gap-1.5 shadow-sm shadow-blue-950"
              title="Split timeline into clips at suggested cut times"
            >
              {isApplying ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Check className="w-3.5 h-3.5" />
              )}
              <span>Apply All Cuts</span>
            </button>
          )}
        </div>

        {/* Status Alerts */}
        {error && (
          <div className="p-2.5 rounded bg-rose-900/30 border border-rose-700/50 text-rose-300 text-xs flex items-center gap-2">
            <AlertCircle className="w-3.5 h-3.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {successMessage && (
          <div className="p-2.5 rounded bg-emerald-900/30 border border-emerald-700/50 text-emerald-300 text-xs flex items-center gap-2">
            <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
            <span>{successMessage}</span>
          </div>
        )}

        {/* 5. Loading State */}
        {isAnalyzing && (
          <div className="py-8 flex flex-col items-center justify-center text-center gap-2 text-nle-textMuted">
            <Loader2 className="w-6 h-6 animate-spin text-emerald-400" />
            <p className="text-xs font-medium text-gray-300">
              Analyzing audio silence & scene transitions...
            </p>
            <p className="text-[11px] text-gray-400">Evaluating noise floor and optical flow</p>
          </div>
        )}

        {/* Initial Prompt State */}
        {!hasAnalyzed && !isAnalyzing && (
          <div className="py-6 text-center text-nle-textMuted flex flex-col items-center gap-2">
            <Scissors className="w-8 h-8 text-gray-400" />
            <p className="text-xs font-medium text-gray-300">No Cuts Analyzed</p>
            <p className="text-[11px] text-gray-400 max-w-xs">
              Select a video file in the media bin and click "Analyze" to detect silence regions and
              scene changes.
            </p>
          </div>
        )}

        {/* 5. Empty State when analyzed but no cuts found */}
        {hasAnalyzed &&
          !isAnalyzing &&
          silenceRegions.length === 0 &&
          sceneChanges.length === 0 &&
          suggestedCutTimes.length === 0 && (
            <div className="py-6 text-center text-nle-textMuted flex flex-col items-center gap-2">
              <CheckCircle2 className="w-8 h-8 text-emerald-500/70" />
              <p className="text-xs font-medium text-gray-300">No Cuts Found</p>
              <p className="text-[11px] text-gray-400 max-w-xs">
                Audio levels are consistent and no sudden scene cuts were detected. Try adjusting
                thresholds.
              </p>
            </div>
          )}

        {/* Analysis Results Display */}
        {hasAnalyzed && !isAnalyzing && (
          <div className="flex flex-col gap-4">
            {/* 2. Detected Silence Regions as deletable chips */}
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between text-[11px] font-semibold text-gray-300 uppercase tracking-wide">
                <span className="flex items-center gap-1.5">
                  <VolumeX className="w-3.5 h-3.5 text-amber-400" />
                  Silence Regions ({silenceRegions.length})
                </span>
                <span className="text-[10px] text-gray-400">Deletable chips</span>
              </div>

              {silenceRegions.length === 0 ? (
                <div className="p-2 rounded bg-nle-bg border border-nle-border text-gray-400 text-[11px]">
                  No silence regions detected.
                </div>
              ) : (
                <div className="flex flex-wrap gap-1.5 max-h-36 overflow-y-auto pr-1">
                  {silenceRegions.map((region, idx) => (
                    <div
                      key={idx}
                      className="inline-flex items-center gap-1.5 px-2 py-1 rounded bg-amber-950/40 border border-amber-800/50 text-amber-200 text-[11px] font-mono group hover:border-amber-600 transition-colors"
                    >
                      <button
                        type="button"
                        onClick={() => onSeek?.(region.start)}
                        title="Seek to silence start"
                        className="hover:underline flex items-center gap-1"
                      >
                        <span>
                          [{region.start.toFixed(1)}s – {region.end.toFixed(1)}s]
                        </span>
                      </button>
                      {/* Deletable X button */}
                      <button
                        type="button"
                        onClick={() => handleDeleteSilenceRegion(idx)}
                        className="text-amber-400/70 hover:text-rose-400 transition-colors ml-0.5"
                        title="Remove silence region"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 3. Scene Change Markers as clickable timestamps */}
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between text-[11px] font-semibold text-gray-300 uppercase tracking-wide">
                <span className="flex items-center gap-1.5">
                  <Clapperboard className="w-3.5 h-3.5 text-blue-400" />
                  Scene Changes ({sceneChanges.length})
                </span>
                <span className="text-[10px] text-gray-400">Click to seek</span>
              </div>

              {sceneChanges.length === 0 ? (
                <div className="p-2 rounded bg-nle-bg border border-nle-border text-gray-400 text-[11px]">
                  No major scene transitions detected.
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-1.5 max-h-36 overflow-y-auto pr-1">
                  {sceneChanges.map((scene, idx) => (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => onSeek?.(scene.time)}
                      className="flex items-center justify-between p-2 rounded bg-blue-950/30 hover:bg-blue-900/40 border border-blue-800/40 hover:border-blue-500 text-left transition-colors group"
                      title="Seek to scene change"
                    >
                      <div className="flex items-center gap-1.5">
                        <Play className="w-2.5 h-2.5 text-blue-400 group-hover:text-blue-300" />
                        <span className="font-mono text-xs font-semibold text-gray-200">
                          {scene.time.toFixed(1)}s
                        </span>
                      </div>
                      <span className="text-[10px] text-blue-300/80 bg-blue-950 px-1 rounded">
                        {Math.round(scene.score * 100)}%
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* Suggested Cut Points */}
            {suggestedCutTimes.length > 0 && (
              <div className="flex flex-col gap-1.5 pt-2 border-t border-nle-border">
                <div className="flex items-center justify-between text-[11px] font-semibold text-gray-300 uppercase tracking-wide">
                  <span className="flex items-center gap-1">
                    <Sparkles className="w-3 h-3 text-emerald-400" />
                    Suggested Cut Points ({suggestedCutTimes.length})
                  </span>
                </div>
                <div className="flex flex-wrap gap-1 max-h-24 overflow-y-auto">
                  {suggestedCutTimes.map((cutTime, idx) => (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => onSeek?.(cutTime)}
                      className="px-1.5 py-0.5 rounded bg-nle-bg hover:bg-emerald-950/60 border border-nle-border hover:border-emerald-600 text-[10px] font-mono text-gray-300 hover:text-emerald-300 transition-colors"
                      title="Seek to cut point"
                    >
                      {cutTime.toFixed(1)}s
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

export default SmartCutPanel;
