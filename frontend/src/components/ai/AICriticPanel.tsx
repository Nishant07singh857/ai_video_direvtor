'use client';

import React, { useState, useEffect, useCallback, useRef } from 'react';
import type { TimelineJSON } from '@/lib/editor';
import {
  ShieldAlert,
  Sparkles,
  ChevronDown,
  ChevronUp,
  AlertTriangle,
  Info,
  CheckCircle2,
  Wand2,
  Loader2,
  RefreshCw,
  Clock,
  Flame,
} from 'lucide-react';
import {
  getAICriticAnalysis,
  runAICriticAutoFix,
  aiCriticApi,
  CriticReport,
} from '@/lib/api';
import { useTimelineStore } from '@/store/timelineStore';

export interface AICriticIssue {
  description: string;
  severity: 'low' | 'medium' | 'high' | 'Low' | 'Medium' | 'High';
  clip_id?: string | null;
  timestamp?: number;
  suggested_fix?: string;
}

export interface AICriticPanelProps {
  projectId?: string;
  timelineId?: string;
  timelineData?: any;
  selectedClipId?: string | null;
  onTimelineRefresh?: () => void | Promise<unknown>;
  onTimelinePatch?: (next: TimelineJSON) => Promise<void>;
  onSeek?: (timestamp: number) => void;
  className?: string;
}

export const AICriticPanel: React.FC<AICriticPanelProps> = ({
  projectId,
  timelineId,
  timelineData,
  selectedClipId,
  onTimelineRefresh,
  onTimelinePatch,
  onSeek,
  className = '',
}) => {
  const [isCollapsed, setIsCollapsed] = useState<boolean>(false);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [isFixing, setIsFixing] = useState<boolean>(false);
  const [score, setScore] = useState<number | null>(null);
  const [grade, setGrade] = useState<string | null>(null);
  const [issues, setIssues] = useState<AICriticIssue[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [revised, setRevised] = useState<any>(null);
  const requestRef = useRef(0);

  // Subscribe to selectedClipId from timeline store if not provided directly
  const storeSelectedClipId = useTimelineStore((state) => state.selectedClipId);
  const activeClipId = selectedClipId !== undefined ? selectedClipId : storeSelectedClipId;

  const loadAnalysis = useCallback(async () => {
    const targetId = projectId || timelineId;
    if (!targetId) return;
    const requestId = ++requestRef.current;
    setIsLoading(true);
    setError(null);
    setSuccessMessage(null);

    try {
      // 1. Call POST /api/v1/ai-critic/analyze with the timeline
      const data = await getAICriticAnalysis(targetId, timelineData);
      if (requestId !== requestRef.current) return;
      setScore(data.score);
      setGrade(data.overall_grade);
      setIssues(
        (data.issues || []).map((iss) => ({
          description: iss.description,
          severity: iss.severity,
          clip_id: iss.clip_id,
        }))
      );
    } catch (err: any) {
      console.error('Failed to get AI Critic analysis:', err);
      // Secondary fallback to POST /ai-critic/analyze with timeline data
      if (timelineId && timelineData) {
        try {
          const res = await aiCriticApi.analyze(timelineId, timelineData);
          const rep: CriticReport = res.data;
          const s = rep.score ?? 0;
          setScore(s);
          setGrade(s > 70 ? 'A' : s >= 40 ? 'B' : 'C');
          setIssues(
            (rep.issues || []).map((i) => ({
              description: i.explanation || i.issue,
              severity: (i.severity?.toLowerCase() || 'medium') as 'low' | 'medium' | 'high',
              clip_id: i.clip_id,
              timestamp: i.timestamp,
              suggested_fix: i.suggested_fix,
            }))
          );
          return;
        } catch {
          // Fall through to error display
        }
      }
      const msg = err.response?.data?.detail || err.message || 'Failed to load AI Critic analysis';
      setError(msg);
    } finally {
      if (requestId === requestRef.current) setIsLoading(false);
    }
  }, [projectId, timelineId, timelineData]);

  // Analyze once on open — not on every clip click (request storm +
  // stale responses overwriting newer ones).
  const analyzedForRef = useRef<string | null>(null);
  useEffect(() => {
    const key = timelineId || projectId || null;
    if (key && analyzedForRef.current !== key) {
      analyzedForRef.current = key;
      void loadAnalysis();
    }
  }, [projectId, timelineId, loadAnalysis]);

  // 4. Auto-Fix button calls POST /api/v1/ai-critic/revise
  const handleAutoFix = async () => {
    const targetId = projectId || timelineId;
    if (!targetId) return;
    setIsFixing(true);
    setError(null);
    setSuccessMessage(null);

    try {
      const result = await runAICriticAutoFix(targetId, timelineData);
      const revisedTimeline = (result as any)?.revised_timeline;
      if (!revisedTimeline?.tracks) {
        throw new Error('Critic ne revised timeline nahi diya.');
      }
      setRevised(revisedTimeline);
      setSuccessMessage('Revised timeline taiyaar hai — Apply ya Discard chuno.');
    } catch (err: any) {
      if (timelineId && timelineData) {
        try {
          const res: any = await aiCriticApi.selfRevise(timelineId, timelineData);
          const revisedTimeline = res?.data?.revised_timeline || res?.data;
          if (revisedTimeline?.tracks) {
            setRevised(revisedTimeline);
            setSuccessMessage('Revised timeline taiyaar hai — Apply ya Discard chuno.');
            return;
          }
        } catch {
          // fall through to error
        }
      }
      const msg = err.response?.data?.detail || err.message || 'Auto-fix operation failed';
      setError(msg);
    } finally {
      setIsFixing(false);
    }
  };

  // 2. Score gauge colors (green >70, yellow 40-70, red <40)
  const getScoreColor = (val: number) => {
    if (val > 70) return 'text-emerald-400';
    if (val >= 40) return 'text-amber-400';
    return 'text-rose-400';
  };

  const getScoreBorder = (val: number) => {
    if (val > 70) return 'border-emerald-500/50 bg-emerald-950/20';
    if (val >= 40) return 'border-amber-500/50 bg-amber-950/20';
    return 'border-rose-500/50 bg-rose-950/20';
  };

  const getScoreStroke = (val: number) => {
    if (val > 70) return '#10b981';
    if (val >= 40) return '#f59e0b';
    return '#f43f5e';
  };

  const getSeverityBadge = (severity: string) => {
    switch (severity.toLowerCase()) {
      case 'high':
        return (
          <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-rose-900/60 text-rose-300 border border-rose-700/60">
            HIGH
          </span>
        );
      case 'medium':
        return (
          <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-900/60 text-amber-300 border border-amber-700/60">
            MED
          </span>
        );
      default:
        return (
          <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-blue-900/60 text-blue-300 border border-blue-700/60">
            LOW
          </span>
        );
    }
  };

  return (
    <div
      className={`bg-nle-panel border border-nle-border rounded-lg overflow-hidden flex flex-col text-white text-xs ${className}`}
    >
      {/* Panel Header */}
      <div
        onClick={() => setIsCollapsed(!isCollapsed)}
        className="flex items-center justify-between p-3 bg-nle-panelLight hover:bg-nle-border/60 cursor-pointer transition-colors border-b border-nle-border select-none"
      >
        <div className="flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-purple-400" />
          <span className="font-semibold text-sm tracking-wide text-gray-200">AI Critic</span>
          {score !== null && (
            <span
              className={`px-2 py-0.5 rounded text-xs font-bold border ${
                score > 70
                  ? 'text-emerald-400 border-emerald-500/60 bg-emerald-950/40'
                  : score >= 40
                  ? 'text-amber-400 border-amber-500/60 bg-amber-950/40'
                  : 'text-rose-400 border-rose-500/60 bg-rose-950/40'
              }`}
            >
              {Math.round(score)}/100
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5 text-gray-400">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              loadAnalysis();
            }}
            disabled={isLoading || isFixing}
            className="p-1 hover:text-white transition-colors"
            title="Refresh AI Critic"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} />
          </button>
          {isCollapsed ? <ChevronDown className="w-4 h-4" /> : <ChevronUp className="w-4 h-4" />}
        </div>
      </div>

      {/* Collapsible Content */}
      {!isCollapsed && (
        <div className="p-3 flex flex-col gap-3">
          {/* Action Toolbar */}
          <div className="flex items-center gap-2">
            <button
              onClick={loadAnalysis}
              disabled={isLoading || isFixing}
              className="flex-1 py-1.5 px-3 bg-purple-600 hover:bg-purple-500 disabled:bg-nle-border disabled:text-gray-400 text-white font-medium rounded transition-colors flex items-center justify-center gap-1.5 shadow-sm shadow-purple-950"
            >
              {isLoading ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Sparkles className="w-3.5 h-3.5" />
              )}
              <span>{score !== null ? 'Re-analyze' : 'Analyze Edit'}</span>
            </button>

            {/* 4. Auto-Fix button with loading spinner */}
            <button
              onClick={handleAutoFix}
              disabled={isFixing || isLoading || issues.length === 0}
              className="py-1.5 px-3 bg-emerald-600 hover:bg-emerald-500 disabled:bg-nle-border disabled:text-gray-400 text-white font-medium rounded transition-colors flex items-center gap-1.5 shadow-sm shadow-emerald-950"
              title="Automatically repair detected issues"
            >
              {isFixing ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Wand2 className="w-3.5 h-3.5" />
              )}
              <span>Auto-Fix</span>
            </button>
          </div>

          {/* Feedback Alerts */}
          {error && !isLoading && (
            <div className="p-2.5 rounded bg-rose-900/30 border border-rose-700/50 text-rose-300 text-xs flex flex-col gap-1.5">
              <div className="flex items-center gap-1.5">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                <span className="font-semibold">Analysis Error</span>
              </div>
              <p className="text-[11px] text-rose-300/80">{error}</p>
              <button
                onClick={loadAnalysis}
                className="self-start px-2 py-0.5 bg-rose-800 hover:bg-rose-700 text-white text-[10px] font-medium rounded flex items-center gap-1 transition-colors mt-0.5"
              >
                <RefreshCw className="w-2.5 h-2.5" /> Retry
              </button>
            </div>
          )}

          {successMessage && (
            <div className="p-2 rounded bg-emerald-900/30 border border-emerald-700/50 text-emerald-300 text-[11px] flex items-center gap-1.5">
              <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
              <span>{successMessage}</span>
            </div>
          )}
          {revised && (
            <div className="flex gap-2">
              <button
                className="flex-1 py-1.5 px-3 bg-emerald-600 hover:bg-emerald-500 text-white font-medium rounded disabled:opacity-50"
                disabled={!onTimelinePatch || isFixing}
                onClick={async () => {
                  if (!onTimelinePatch) return;
                  setIsFixing(true); setError(null);
                  try {
                    await onTimelinePatch(revised as TimelineJSON);
                    setRevised(null);
                    setSuccessMessage('Revised timeline apply ho gayi.');
                    await onTimelineRefresh?.();
                    await loadAnalysis();
                  } catch (err: any) {
                    setError(err?.message || 'Revised timeline apply nahi hui');
                  } finally { setIsFixing(false); }
                }}>
                Apply revised
              </button>
              <button
                className="flex-1 py-1.5 px-3 bg-neutral-800 hover:bg-neutral-700 text-white font-medium rounded"
                onClick={() => { setRevised(null); setSuccessMessage(null); }}>
                Discard
              </button>
            </div>
          )}

          {/* 5. Loading Skeleton */}
          {isLoading && (
            <div className="flex flex-col gap-3 animate-pulse">
              <div className="h-24 bg-gray-800/60 rounded-xl border border-gray-700/40 p-3 flex items-center gap-3">
                <div className="w-16 h-16 rounded-full bg-gray-700/60 shrink-0" />
                <div className="flex-1 space-y-2">
                  <div className="h-3.5 bg-gray-700/60 rounded w-2/3" />
                  <div className="h-3 bg-gray-700/60 rounded w-1/2" />
                </div>
              </div>
              <div className="h-3 bg-gray-700/60 rounded w-1/3 mt-1" />
              <div className="space-y-2">
                <div className="h-12 bg-gray-800/60 rounded-lg border border-gray-700/40" />
                <div className="h-12 bg-gray-800/60 rounded-lg border border-gray-700/40" />
              </div>
            </div>
          )}

          {/* Empty State */}
          {!isLoading && score === null && !error && (
            <div className="py-6 text-center text-nle-textMuted flex flex-col items-center gap-2">
              <ShieldAlert className="w-8 h-8 text-gray-400" />
              <p className="text-xs font-medium text-gray-300">No Critique Available</p>
              <p className="text-[11px] text-gray-400 max-w-xs">
                Click "Analyze Edit" to evaluate pacing, story coherence, and continuity.
              </p>
            </div>
          )}

          {/* 2. Score Gauge & 3. Issues List */}
          {!isLoading && score !== null && (
            <div className="flex flex-col gap-3">
              {/* Score Gauge */}
              <div className={`p-3.5 rounded-xl border flex items-center gap-4 ${getScoreBorder(score)}`}>
                <div className="relative w-18 h-18 shrink-0 flex items-center justify-center">
                  <svg className="w-18 h-18 -rotate-90" viewBox="0 0 80 80">
                    <circle
                      cx="40"
                      cy="40"
                      r="32"
                      stroke="#27272a"
                      strokeWidth="6"
                      fill="transparent"
                    />
                    <circle
                      cx="40"
                      cy="40"
                      r="32"
                      stroke={getScoreStroke(score)}
                      strokeWidth="6"
                      fill="transparent"
                      strokeDasharray={201}
                      strokeDashoffset={201 - (201 * Math.min(100, Math.max(0, score))) / 100}
                      strokeLinecap="round"
                      className="transition-all duration-700 ease-out"
                    />
                  </svg>
                  <div className="absolute inset-0 flex flex-col items-center justify-center">
                    <span className={`text-xl font-black ${getScoreColor(score)}`}>
                      {Math.round(score)}
                    </span>
                    <span className="text-[8px] text-gray-400 uppercase font-semibold">Score</span>
                  </div>
                </div>

                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="text-xs font-bold text-gray-200">Overall Rating</span>
                    {grade && (
                      <span className="px-1.5 py-0.5 rounded text-[10px] font-black bg-purple-900/60 text-purple-300 border border-purple-700/60">
                        Grade {grade}
                      </span>
                    )}
                  </div>
                  <p className="text-[11px] text-gray-400 mt-1">
                    {score > 70
                      ? 'Pacing and narrative continuity are strong.'
                      : score >= 40
                      ? 'Moderate issues detected. Auto-fix recommended.'
                      : 'Critical continuity or pacing defects found.'}
                  </p>
                  {activeClipId && (
                    <div className="mt-1 text-[10px] text-blue-400 flex items-center gap-1">
                      <Flame className="w-3 h-3" />
                      <span>Inspecting clip: {activeClipId.slice(0, 10)}</span>
                    </div>
                  )}
                </div>
              </div>

              {/* 3. Issues List */}
              <div className="flex flex-col gap-1.5">
                <div className="flex items-center justify-between font-semibold text-gray-300 text-[11px] uppercase tracking-wider">
                  <span className="flex items-center gap-1.5">
                    <AlertTriangle className="w-3 h-3 text-amber-400" />
                    Detected Issues ({issues.length})
                  </span>
                </div>

                {issues.length === 0 ? (
                  <div className="p-3 rounded-lg bg-emerald-950/20 border border-emerald-800/40 text-emerald-300 text-xs flex items-center gap-2">
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                    <span>No critical issues detected. Edit is well-balanced!</span>
                  </div>
                ) : (
                  <div className="flex flex-col gap-1.5 max-h-56 overflow-y-auto pr-1">
                    {issues.map((issue, idx) => (
                      <div
                        key={idx}
                        className={`p-2.5 rounded-lg border flex flex-col gap-1 transition-all ${
                          activeClipId && issue.clip_id === activeClipId
                            ? 'bg-blue-950/40 border-blue-500 ring-1 ring-blue-500'
                            : 'bg-nle-bg border-nle-border hover:border-gray-600'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-1.5">
                          <span className="font-semibold text-gray-200 text-xs leading-snug">
                            {issue.description}
                          </span>
                          <div className="shrink-0">{getSeverityBadge(issue.severity)}</div>
                        </div>

                        <div className="flex items-center gap-2 mt-0.5">
                          {issue.clip_id && (
                            <span className="font-mono text-[10px] text-gray-400 bg-nle-panel px-1.5 py-0.5 rounded border border-nle-border">
                              Clip: {issue.clip_id}
                            </span>
                          )}
                          {issue.timestamp !== undefined && (
                            <button
                              type="button"
                              onClick={() => onSeek?.(issue.timestamp!)}
                              title="Jump to timestamp"
                              className="px-1.5 py-0.5 bg-nle-panel hover:bg-blue-600 rounded text-[10px] font-mono text-blue-300 hover:text-white transition-colors flex items-center gap-0.5"
                            >
                              <Clock className="w-2.5 h-2.5" />
                              {issue.timestamp.toFixed(1)}s
                            </button>
                          )}
                        </div>

                        {issue.suggested_fix && (
                          <div className="text-[10px] text-amber-300/90 font-medium mt-0.5">
                            Fix: {issue.suggested_fix}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default AICriticPanel;
