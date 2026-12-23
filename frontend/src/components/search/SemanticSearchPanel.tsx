'use client';

import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Search,
  Film,
  MessageSquare,
  Clock,
  Sparkles,
  Loader2,
  X,
  Play,
  AlertCircle,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { searchApi } from '@/lib/api';

export type SearchMode = 'shots' | 'transcript';

export interface ShotResultItem {
  shot_id: string;
  score: number;
  start_time: number;
  end_time?: number;
  media_id?: string;
  description: string;
  thumbnail_url: string;
}

export interface TranscriptResultItem {
  segment_id: string;
  text: string;
  start_time: number;
  end_time: number;
  media_id: string;
}

export interface SemanticSearchPanelProps {
  projectId?: string;
  onSeek?: (timestamp: number) => void;
  className?: string;
}

function formatTimecode(seconds: number): string {
  if (isNaN(seconds) || seconds < 0) return '00:00.0';
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${mins.toString().padStart(2, '0')}:${secs.toFixed(1).padStart(4, '0')}`;
}

export function SemanticSearchPanel({
  projectId,
  onSeek,
  className,
}: SemanticSearchPanelProps) {
  const [query, setQuery] = useState('');
  const [mode, setMode] = useState<SearchMode>('shots');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [shotResults, setShotResults] = useState<ShotResultItem[]>([]);
  const [transcriptResults, setTranscriptResults] = useState<TranscriptResultItem[]>([]);
  const [hasSearched, setHasSearched] = useState(false);

  // Debounced search trigger (300ms)
  const debounceTimerRef = useRef<NodeJS.Timeout | null>(null);

  const executeSearch = useCallback(
    async (searchTerm: string, searchMode: SearchMode) => {
      const trimmed = searchTerm.trim();
      if (!trimmed) {
        setShotResults([]);
        setTranscriptResults([]);
        setHasSearched(false);
        setLoading(false);
        setError(null);
        return;
      }

      setLoading(true);
      setError(null);
      setHasSearched(true);

      try {
        if (searchMode === 'shots') {
          const res = await searchApi.searchShots(trimmed, projectId, 10);
          const shots: ShotResultItem[] = res.data?.shots || [];
          setShotResults(shots);
        } else {
          const res = await searchApi.searchTranscript(trimmed, projectId, 10);
          const results: TranscriptResultItem[] = res.data?.results || [];
          setTranscriptResults(results);
        }
      } catch (err: any) {
        console.error('Search error:', err);
        setError(err.response?.data?.detail || err.message || 'Failed to perform search');
      } finally {
        setLoading(false);
      }
    },
    [projectId]
  );

  useEffect(() => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
    }

    if (!query.trim()) {
      setShotResults([]);
      setTranscriptResults([]);
      setHasSearched(false);
      setLoading(false);
      return;
    }

    setLoading(true);
    debounceTimerRef.current = setTimeout(() => {
      void executeSearch(query, mode);
    }, 300);

    return () => {
      if (debounceTimerRef.current) {
        clearTimeout(debounceTimerRef.current);
      }
    };
  }, [query, mode, executeSearch]);

  const handleCardClick = (timestamp: number) => {
    if (onSeek) {
      onSeek(timestamp);
    }
  };

  const clearQuery = () => {
    setQuery('');
    setShotResults([]);
    setTranscriptResults([]);
    setHasSearched(false);
    setError(null);
  };

  return (
    <div
      className={cn(
        'flex flex-col h-full w-full bg-gray-900 border border-gray-800 rounded-xl text-gray-100 overflow-hidden shadow-lg',
        className
      )}
    >
      {/* Header and Mode Toggle */}
      <div className="p-4 border-b border-gray-800 space-y-3 bg-gray-900/90 backdrop-blur-sm">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-primary-400">
            <Sparkles className="w-4 h-4 text-primary-400 animate-pulse" />
            <h3 className="text-sm font-semibold tracking-wide text-gray-100">
              Semantic Search
            </h3>
          </div>
          <span className="text-[11px] text-gray-400 font-mono">
            Phase 10 Engine
          </span>
        </div>

        {/* Search Mode Toggle */}
        <div className="flex p-1 bg-gray-800/80 rounded-lg border border-gray-700/60">
          <button
            type="button"
            onClick={() => setMode('shots')}
            className={cn(
              'flex-1 flex items-center justify-center gap-2 py-1.5 px-3 rounded-md text-xs font-medium transition-all duration-150',
              mode === 'shots'
                ? 'bg-primary-600 text-white shadow-sm'
                : 'text-gray-400 hover:text-gray-200 hover:bg-gray-700/50'
            )}
          >
            <Film className="w-3.5 h-3.5" />
            Shots
          </button>
          <button
            type="button"
            onClick={() => setMode('transcript')}
            className={cn(
              'flex-1 flex items-center justify-center gap-2 py-1.5 px-3 rounded-md text-xs font-medium transition-all duration-150',
              mode === 'transcript'
                ? 'bg-primary-600 text-white shadow-sm'
                : 'text-gray-400 hover:text-gray-200 hover:bg-gray-700/50'
            )}
          >
            <MessageSquare className="w-3.5 h-3.5" />
            Transcript
          </button>
        </div>

        {/* Search Input Bar */}
        <div className="relative">
          <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400">
            {loading ? (
              <Loader2 className="w-4 h-4 animate-spin text-primary-400" />
            ) : (
              <Search className="w-4 h-4" />
            )}
          </div>
          <input
            type="search"
            aria-label={mode === 'shots' ? 'Search shots' : 'Search dialogue'}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={
              mode === 'shots'
                ? 'Search shots (e.g. "red car driving fast", "close up interview")…'
                : 'Search dialogue (e.g. "he said goodbye", "welcome back")…'
            }
            className="w-full pl-9 pr-8 py-2 bg-gray-800 border border-gray-700/70 rounded-lg text-xs text-gray-100 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent transition"
          />
          {query && (
            <button
              onClick={clearQuery}
              className="absolute inset-y-0 right-0 pr-3 flex items-center text-gray-400 hover:text-gray-200"
              title="Clear search" aria-label="Clear search"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Results / Skeletons / Empty states */}
      <div className="flex-1 overflow-y-auto p-3 space-y-2.5">
        {error && (
          <div role="alert" className="flex items-center gap-2 p-3 bg-red-950/40 border border-red-800/60 rounded-lg text-xs text-red-300">
            <AlertCircle className="w-4 h-4 flex-shrink-0 text-red-400" />
            <span>{error}</span>
          </div>
        )}

        {/* Loading Skeletons */}
        {loading && (
          <div className="space-y-2.5">
            {[1, 2, 3, 4].map((i) => (
              <div
                key={i}
                className="flex gap-3 p-2.5 rounded-lg border border-gray-800 bg-gray-800/40 animate-pulse"
              >
                <div className="w-20 h-14 bg-gray-700/60 rounded flex-shrink-0" />
                <div className="flex-1 space-y-2 py-1">
                  <div className="h-3 bg-gray-700/60 rounded w-3/4" />
                  <div className="h-2.5 bg-gray-700/40 rounded w-1/2" />
                  <div className="h-2 bg-gray-700/30 rounded w-1/4" />
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Loaded Shot Results */}
        {!loading && mode === 'shots' && (
          <>
            {shotResults.length > 0 ? (
              shotResults.map((shot) => {
                const matchPct = Math.round((shot.score || 0) * 100);
                return (
                  <button
                    type="button"
                    key={shot.shot_id}
                    onClick={() => handleCardClick(shot.start_time)}
                    aria-label={`Seek to ${formatTimecode(shot.start_time)}: ${shot.description}`}
                    className="group relative flex w-full gap-3 p-2.5 rounded-lg border border-gray-800 bg-gray-800/50 hover:bg-gray-800 hover:border-primary-500/40 transition-all cursor-pointer text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
                  >
                    {/* Thumbnail */}
                    <div className="relative w-20 h-14 rounded overflow-hidden bg-gray-950 border border-gray-700/50 flex-shrink-0 flex items-center justify-center">
                      {shot.thumbnail_url ? (
                        <img loading="lazy" decoding="async"
                          src={shot.thumbnail_url}
                          alt={shot.description}
                          className="w-full h-full object-cover"
                          onError={(e) => {
                            // Fallback to placeholder icon
                            e.currentTarget.style.display = 'none';
                          }}
                        />
                      ) : null}
                      <Film className="w-6 h-6 text-gray-400 absolute" />
                      <div className="absolute inset-0 bg-black/30 opacity-0 group-hover:opacity-100 flex items-center justify-center transition-opacity">
                        <Play className="w-4 h-4 text-white fill-current" />
                      </div>
                    </div>

                    {/* Content */}
                    <div className="flex-1 min-w-0 flex flex-col justify-between">
                      <div>
                        <div className="flex items-center justify-between gap-1 mb-1">
                          <span
                            className={cn(
                              'text-[10px] font-bold px-1.5 py-0.5 rounded-full border',
                              matchPct >= 80
                                ? 'bg-emerald-950/60 border-emerald-500/50 text-emerald-400'
                                : matchPct >= 50
                                ? 'bg-cyan-950/60 border-cyan-500/50 text-cyan-400'
                                : 'bg-amber-950/60 border-amber-500/50 text-amber-400'
                            )}
                          >
                            {matchPct}% Match
                          </span>
                          <span className="flex items-center gap-1 text-[10px] font-mono text-gray-400">
                            <Clock className="w-2.5 h-2.5" />
                            {formatTimecode(shot.start_time)}
                          </span>
                        </div>
                        <p className="text-xs text-gray-200 line-clamp-2 leading-relaxed">
                          {shot.description}
                        </p>
                      </div>
                    </div>
                  </button>
                );
              })
            ) : hasSearched ? (
              <div className="text-center py-8 text-gray-400 space-y-1">
                <Film className="w-7 h-7 mx-auto text-gray-400 mb-2" />
                <p className="text-xs font-medium">No matching video shots found</p>
                <p className="text-[11px] text-gray-400">
                  Try searching for camera movements, actions, or dialogue.
                </p>
              </div>
            ) : null}
          </>
        )}

        {/* Loaded Transcript Results */}
        {!loading && mode === 'transcript' && (
          <>
            {transcriptResults.length > 0 ? (
              transcriptResults.map((seg) => (
                <button
                  type="button"
                  key={seg.segment_id}
                  onClick={() => handleCardClick(seg.start_time)}
                  aria-label={`Seek to dialogue at ${formatTimecode(seg.start_time)}: ${seg.text}`}
                  className="group block w-full p-3 rounded-lg border border-gray-800 bg-gray-800/50 hover:bg-gray-800 hover:border-primary-500/40 transition-all cursor-pointer space-y-1.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
                >
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="flex items-center gap-1 text-primary-400 font-mono">
                      <Clock className="w-3 h-3" />
                      {formatTimecode(seg.start_time)} – {formatTimecode(seg.end_time)}
                    </span>
                    <span className="text-[10px] text-gray-400 group-hover:text-primary-300 transition-colors flex items-center gap-1">
                      Seek to dialogue <Play className="w-2.5 h-2.5 fill-current" />
                    </span>
                  </div>
                  <p className="text-xs text-gray-200 italic leading-snug pl-2 border-l-2 border-primary-500/50">
                    &ldquo;{seg.text}&rdquo;
                  </p>
                </button>
              ))
            ) : hasSearched ? (
              <div className="text-center py-8 text-gray-400 space-y-1">
                <MessageSquare className="w-7 h-7 mx-auto text-gray-400 mb-2" />
                <p className="text-xs font-medium">No dialogue matches found</p>
                <p className="text-[11px] text-gray-400">
                  Try searching for spoken keywords or shorter phrases.
                </p>
              </div>
            ) : null}
          </>
        )}

        {/* Initial Empty State */}
        {!hasSearched && !loading && (
          <div className="text-center py-12 text-gray-400 space-y-2">
            <Search className="w-8 h-8 mx-auto text-gray-400 mb-1" />
            <p className="text-xs font-medium text-gray-300">
              Instant Semantic Search
            </p>
            <p className="text-[11px] text-gray-400 max-w-xs mx-auto">
              Type keywords above to discover relevant video shots by visual narrative or find spoken words in the transcript.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
