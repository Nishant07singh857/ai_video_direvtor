'use client';

import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Loader2, Scissors, RefreshCw, AlertCircle, Sparkles, Volume2 } from 'lucide-react';
import { analysisApi, editingApi, analyzeSmartCuts } from '@/lib/api';

export interface TranscriptWord {
  id: string;
  text: string;
  start: number;
  end: number;
  isFiller?: boolean;
  isSilence?: boolean;
  speakerId?: string;
  confidence?: number;
}

export interface TranscriptPanelProps {
  mediaId?: string;
  projectId?: string;
  timelineId?: string;
  currentTime?: number;
  words?: TranscriptWord[];
  onSeek?: (timestamp: number) => void;
  onDeleteSegment?: (start: number, end: number) => void;
  onCutSuccess?: () => void;
  onRemoveFillers?: () => void;
  onRemoveSilences?: () => void;
}

const COMMON_FILLERS = new Set([
  'um', 'uh', 'er', 'ah', 'like', 'you know', 'hmm', 'so', 'basically', 'actually', 'literally'
]);

export const TranscriptPanel: React.FC<TranscriptPanelProps> = ({
  mediaId,
  projectId,
  timelineId,
  currentTime,
  words: initialWords,
  onSeek,
  onDeleteSegment,
  onCutSuccess,
  onRemoveFillers,
  onRemoveSilences,
}) => {
  const [words, setWords] = useState<TranscriptWord[]>(initialWords || []);
  const [selectedWordIds, setSelectedWordIds] = useState<Set<string>>(new Set());
  const [lastSelectedId, setLastSelectedId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [isCutting, setIsCutting] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [cutMessage, setCutMessage] = useState<string | null>(null);

  // Sync initialWords if prop changes and mediaId is not driving state
  useEffect(() => {
    if (initialWords && initialWords.length > 0 && !mediaId) {
      setWords(initialWords);
    }
  }, [initialWords, mediaId]);

  // Use real Whisper word timings when provided; otherwise emit segment-level entries honestly without fabricating word timings
  const parseSegmentsToWords = useCallback((segments: any[]): TranscriptWord[] => {
    const parsedWords: TranscriptWord[] = [];

    segments.forEach((seg, segIdx) => {
      if (Array.isArray(seg.words) && seg.words.length > 0) {
        seg.words.forEach((wObj: any, wIdx: number) => {
          const wordText = String(wObj.word ?? wObj.text ?? '').trim();
          if (!wordText) return;
          const cleanWord = wordText.toLowerCase().replace(/[^a-z0-9']/g, '');
          parsedWords.push({
            id: `${seg.id || segIdx}_${wIdx}`,
            text: wordText,
            start: Number(Number(wObj.start ?? seg.start_time ?? seg.start ?? 0).toFixed(2)),
            end: Number(Number(wObj.end ?? seg.end_time ?? seg.end ?? 0).toFixed(2)),
            isFiller: COMMON_FILLERS.has(cleanWord),
            speakerId: seg.speaker_id,
            confidence: wObj.probability ?? seg.confidence,
          });
        });
        return;
      }

      const segText = (seg.text || '').trim();
      if (!segText) return;
      const segStart = Number(seg.start_time ?? seg.start ?? 0);
      const segEnd = Math.max(segStart, Number(seg.end_time ?? seg.end ?? segStart));
      const cleanSeg = segText.toLowerCase().replace(/[^a-z0-9']/g, '');
      parsedWords.push({
        id: `${seg.id || segIdx}_seg`,
        text: segText,
        start: Number(segStart.toFixed(2)),
        end: Number(segEnd.toFixed(2)),
        isFiller: COMMON_FILLERS.has(cleanSeg),
        speakerId: seg.speaker_id,
        confidence: seg.confidence,
      });
    });

    return parsedWords;
  }, []);

  // Fetch transcript from backend API
  const fetchTranscript = useCallback(async () => {
    if (!mediaId) return;

    setIsLoading(true);
    setError(null);
    try {
      const response = await analysisApi.getTranscript(mediaId);
      const data = response.data;
      const rawSegments = Array.isArray(data)
        ? data
        : data?.transcript || data?.segments || [];

      if (rawSegments.length > 0) {
        const parsed = parseSegmentsToWords(rawSegments);
        setWords(parsed);
      } else {
        setWords([]);
      }
    } catch (err: any) {
      console.error('Failed to load transcript:', err);
      const msg = err.response?.data?.detail || err.message || 'Failed to fetch transcript';
      setError(msg);
    } finally {
      setIsLoading(false);
    }
  }, [mediaId, parseSegmentsToWords]);

  useEffect(() => {
    if (mediaId) {
      fetchTranscript();
    }
  }, [mediaId, fetchTranscript]);

  // Handle word selection and seeking
  const handleWordClick = (word: TranscriptWord, event: React.MouseEvent) => {
    // Notify parent to seek / highlight video preview
    if (onSeek) {
      onSeek(word.start);
    }

    const newSelection = new Set(selectedWordIds);

    // Range selection with Shift key
    if (event.shiftKey && lastSelectedId) {
      const lastIndex = words.findIndex((w) => w.id === lastSelectedId);
      const currentIndex = words.findIndex((w) => w.id === word.id);

      if (lastIndex !== -1 && currentIndex !== -1) {
        const startIdx = Math.min(lastIndex, currentIndex);
        const endIdx = Math.max(lastIndex, currentIndex);

        for (let i = startIdx; i <= endIdx; i++) {
          newSelection.add(words[i].id);
        }
      }
    } else {
      // Toggle selection
      if (newSelection.has(word.id)) {
        newSelection.delete(word.id);
      } else {
        newSelection.add(word.id);
      }
      setLastSelectedId(word.id);
    }

    setSelectedWordIds(newSelection);
  };

  // Perform transcript cut
  const handleCutSelected = async () => {
    if (selectedWordIds.size === 0) return;

    const selectedWords = words.filter((w) => selectedWordIds.has(w.id));
    if (selectedWords.length === 0) return;

    const minStart = Math.min(...selectedWords.map((w) => w.start));
    const maxEnd = Math.max(...selectedWords.map((w) => w.end));

    setIsCutting(true);
    setCutMessage(null);
    setError(null);

    try {
      // Call POST /api/v1/editing/transcript-cut
      await editingApi.transcriptCut({
        project_id: projectId,
        timeline_id: timelineId,
        media_id: mediaId,
        start_time: minStart,
        end_time: maxEnd,
      });

      // Local optimistic update
      setWords((prev) => prev.filter((w) => !selectedWordIds.has(w.id)));
      setSelectedWordIds(new Set());
      setLastSelectedId(null);
      setCutMessage(`Cut segment [${minStart.toFixed(1)}s - ${maxEnd.toFixed(1)}s] successfully`);

      if (onDeleteSegment) {
        onDeleteSegment(minStart, maxEnd);
      }
      if (onCutSuccess) {
        onCutSuccess();
      }

      setTimeout(() => setCutMessage(null), 3000);
    } catch (err: any) {
      console.error('Cut failed:', err);
      const msg = err?.response?.data?.detail || err?.message || 'Cut operation failed';
      setError(msg);
    } finally {
      setIsCutting(false);
    }
  };

  // Quick action: Remove all fillers
  const handleRemoveAllFillers = () => {
    const fillerWords = words.filter((w) => w.isFiller);
    if (fillerWords.length === 0) return;

    const fillerIds = new Set(fillerWords.map((w) => w.id));
    setSelectedWordIds(fillerIds);

    if (onRemoveFillers) {
      onRemoveFillers();
    }
  };

  // Quick action: Detect real silence intervals from FFmpeg SmartCut and select them
  const handleRemoveSilences = async () => {
    const existingSilences = words.filter((w) => w.isSilence);
    if (existingSilences.length > 0) {
      setSelectedWordIds(new Set(existingSilences.map((w) => w.id)));
      onRemoveSilences?.();
      return;
    }

    if (!mediaId) {
      setError('Select a media asset to detect silence intervals.');
      return;
    }

    setError(null);
    setIsLoading(true);
    try {
      const analysis = await analyzeSmartCuts(mediaId);
      const regions = Array.isArray(analysis?.silence_regions) ? analysis.silence_regions : [];
      if (regions.length === 0) {
        setCutMessage('No silent segments detected in this media asset.');
        setTimeout(() => setCutMessage(null), 3000);
        return;
      }

      const silenceItems: TranscriptWord[] = regions.map((r, idx) => ({
        id: `silence_${idx}_${r.start.toFixed(2)}`,
        text: `[silence ${r.duration.toFixed(1)}s]`,
        start: Number(r.start.toFixed(2)),
        end: Number(r.end.toFixed(2)),
        isSilence: true,
      }));

      setWords((prev) => {
        const nonSilence = prev.filter((w) => !w.isSilence);
        return [...nonSilence, ...silenceItems].sort((a, b) => a.start - b.start);
      });
      setSelectedWordIds(new Set(silenceItems.map((s) => s.id)));
      onRemoveSilences?.();
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Failed to detect silence segments');
    } finally {
      setIsLoading(false);
    }
  };

  const selectedCount = selectedWordIds.size;
  const selectedTimeRange = useMemo(() => {
    if (selectedCount === 0) return null;
    const selected = words.filter((w) => selectedWordIds.has(w.id));
    if (selected.length === 0) return null;
    const s = Math.min(...selected.map((w) => w.start));
    const e = Math.max(...selected.map((w) => w.end));
    return `${s.toFixed(1)}s - ${e.toFixed(1)}s (${(e - s).toFixed(1)}s)`;
  }, [words, selectedWordIds, selectedCount]);

  return (
    <div className="flex flex-col h-full bg-nle-panel text-white p-4 select-none">
      {/* Top Header */}
      <div className="flex flex-wrap justify-between items-center mb-3 border-b border-nle-border pb-3 gap-2">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-sm tracking-wide uppercase text-nle-textMuted flex items-center gap-1.5">
            <Volume2 className="w-4 h-4 text-blue-400" />
            Transcript Editor
          </span>
          {words.length > 0 && (
            <span className="text-xs px-2 py-0.5 rounded bg-nle-border text-gray-300">
              {words.length} words
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {mediaId && (
            <button
              onClick={fetchTranscript}
              disabled={isLoading}
              title="Refresh Transcript" aria-label="Refresh Transcript"
              className="p-1.5 bg-nle-panelLight hover:bg-nle-border text-gray-300 hover:text-white rounded border border-nle-border transition-colors disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} />
            </button>
          )}

          <button
            onClick={handleRemoveAllFillers}
            disabled={words.length === 0 || isLoading}
            className="px-2.5 py-1 bg-amber-900/40 hover:bg-amber-800/60 text-amber-300 border border-amber-700/50 rounded text-xs font-medium transition-colors disabled:opacity-40"
          >
            Select Fillers
          </button>

          <button
            onClick={() => void handleRemoveSilences()}
            disabled={(!mediaId && words.length === 0) || isLoading}
            className="px-2.5 py-1 bg-emerald-900/40 hover:bg-emerald-800/60 text-emerald-300 border border-emerald-700/50 rounded text-xs font-medium transition-colors disabled:opacity-40"
          >
            Select Silences
          </button>

          <button
            onClick={handleCutSelected}
            disabled={selectedCount === 0 || isCutting}
            className={`px-3 py-1 rounded text-xs font-semibold flex items-center gap-1.5 transition-all shadow-sm ${
              selectedCount > 0
                ? 'bg-rose-600 hover:bg-rose-500 text-white shadow-rose-900/30'
                : 'bg-nle-panelLight text-gray-400 border border-nle-border cursor-not-allowed'
            }`}
          >
            {isCutting ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Scissors className="w-3.5 h-3.5" />
            )}
            Cut {selectedCount > 0 ? `(${selectedCount})` : ''}
          </button>
        </div>
      </div>

      {/* Status Messages */}
      {cutMessage && (
        <div className="mb-2 p-2 rounded bg-emerald-900/30 border border-emerald-600/50 text-emerald-300 text-xs flex items-center gap-1.5 animate-in fade-in">
          <Sparkles className="w-3.5 h-3.5 shrink-0" />
          <span>{cutMessage}</span>
        </div>
      )}

      {error && (
        <div className="mb-2 p-2 rounded bg-rose-900/30 border border-rose-600/50 text-rose-300 text-xs flex items-center justify-between gap-1.5">
          <div className="flex items-center gap-1.5">
            <AlertCircle className="w-3.5 h-3.5 shrink-0" />
            <span>{error}</span>
          </div>
          {mediaId && (
            <button
              onClick={fetchTranscript}
              className="underline text-rose-200 hover:text-white text-xs ml-2"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {/* Selection info strip */}
      {selectedTimeRange && (
        <div className="mb-2 px-2.5 py-1 rounded bg-blue-950/40 border border-blue-800/40 text-blue-300 text-xs flex items-center justify-between">
          <span>Range: {selectedTimeRange}</span>
          <button
            onClick={() => setSelectedWordIds(new Set())}
            className="text-gray-400 hover:text-white ml-2 underline text-[11px]"
          >
            Clear
          </button>
        </div>
      )}

      {/* Main Words Flow Container */}
      <div className="flex-1 overflow-y-auto bg-nle-bg p-4 rounded-md border border-nle-border shadow-inner">
        {isLoading ? (
          <div className="flex flex-col items-center justify-center h-full text-nle-textMuted py-12 gap-2">
            <Loader2 className="w-7 h-7 animate-spin text-blue-500" />
            <p className="text-sm">Fetching transcript from media...</p>
          </div>
        ) : words.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-full text-nle-textMuted py-12 text-center">
            <p className="text-sm font-medium">No transcript available</p>
            <p className="text-xs text-gray-400 mt-1 max-w-xs">
              {mediaId
                ? 'Generate subtitles or audio analysis for this media asset to view and cut text.'
                : 'Select an active media asset to view its transcript.'}
            </p>
          </div>
        ) : (
          <div className="leading-relaxed text-sm md:text-base flex flex-wrap gap-y-1.5">
            {words.map((word) => {
              const isSelected = selectedWordIds.has(word.id);
              const isCurrent =
                currentTime !== undefined &&
                currentTime >= word.start &&
                currentTime <= word.end;

              let wordClass =
                'cursor-pointer inline-block mx-0.5 px-1 py-0.5 rounded transition-all select-none ';

              if (isSelected) {
                wordClass += 'bg-rose-600 text-white font-medium shadow-sm ';
              } else if (isCurrent) {
                wordClass += 'bg-blue-600 text-white font-semibold ring-2 ring-blue-400 ';
              } else if (word.isFiller) {
                wordClass +=
                  'bg-amber-950/40 text-amber-300 underline decoration-amber-500/60 decoration-wavy hover:bg-amber-900/50 ';
              } else if (word.isSilence) {
                wordClass += 'text-gray-400 italic opacity-60 hover:opacity-100 ';
              } else {
                wordClass += 'text-gray-200 hover:bg-nle-panelLight hover:text-white ';
              }

              return (
                <span
                  key={word.id}
                  className={wordClass}
                  onClick={(e) => handleWordClick(word, e)}
                  title={`[${word.start.toFixed(2)}s - ${word.end.toFixed(2)}s] Click to seek, Shift+Click to range-select`}
                >
                  {word.isSilence ? '[silence]' : word.text}
                </span>
              );
            })}
          </div>
        )}
      </div>

      {/* Footer Helper */}
      <div className="mt-2 text-[11px] text-nle-textMuted flex items-center justify-between">
        <span>Click word to jump video • Shift+click to select range • "Cut" removes segment</span>
        {words.length > 0 && (
          <span className="text-gray-400">Total: {words[words.length - 1]?.end.toFixed(1)}s</span>
        )}
      </div>
    </div>
  );
};
export default TranscriptPanel;
