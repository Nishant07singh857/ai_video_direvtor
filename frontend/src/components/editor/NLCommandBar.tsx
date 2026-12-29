'use client';

import React, { useState, useEffect, useRef, useCallback } from 'react';
import {
  Sparkles,
  Command,
  Search,
  Check,
  X,
  Loader2,
  AlertCircle,
  ArrowRight,
  Sliders,
  RefreshCw,
} from 'lucide-react';
import { editingApi, errorMessage } from '@/lib/api';
import { useFocusTrap } from '@/lib/useFocusTrap';

export interface NLCommandBarProps {
  projectId: string;
  timelineId: string;
  isOpen?: boolean;
  onClose?: () => void;
  onTimelineRefresh?: () => void;
}

interface CommandResponse {
  message?: string;
  proposed_changes?: string;
  explanation?: string;
  status?: string;
  diff?: any[];
  operations?: any[];
}

const PRESET_PROMPTS = [
  'Make first 20 seconds faster',
  'Add crossfade between clips 1 and 2',
  'Remove silent pauses',
  'Trim intro by 3 seconds',
  'Balance audio dialogue levels',
];

export const NLCommandBar: React.FC<NLCommandBarProps> = ({
  projectId,
  timelineId,
  isOpen: controlledIsOpen,
  onClose: controlledOnClose,
  onTimelineRefresh,
}) => {
  const [internalIsOpen, setInternalIsOpen] = useState<boolean>(false);
  const isPaletteOpen = controlledIsOpen !== undefined ? controlledIsOpen : internalIsOpen;

  const [command, setCommand] = useState<string>('');
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [isApplying, setIsApplying] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [aiResult, setAiResult] = useState<CommandResponse | null>(null);
  const [successNotice, setSuccessNotice] = useState<string | null>(null);

  const inputRef = useRef<HTMLInputElement>(null);
  const paletteRef = useFocusTrap(isPaletteOpen);

  const handleClose = useCallback(() => {
    if (controlledOnClose) {
      controlledOnClose();
    } else {
      setInternalIsOpen(false);
    }
    setAiResult(null);
    setError(null);
    setSuccessNotice(null);
  }, [controlledOnClose]);

  const handleOpen = useCallback(() => {
    setInternalIsOpen(true);
    setError(null);
    setSuccessNotice(null);
  }, []);

  // Keyboard shortcut listener: Ctrl+Space (or Cmd+Space)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      // Ctrl+Space or Cmd+Space
      if ((e.ctrlKey || e.metaKey) && (e.code === 'Space' || e.key === ' ')) {
        e.preventDefault();
        if (isPaletteOpen) {
          handleClose();
        } else {
          handleOpen();
        }
      }
      // Esc to close
      if (e.key === 'Escape' && isPaletteOpen) {
        e.preventDefault();
        handleClose();
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isPaletteOpen, handleClose, handleOpen]);

  // Focus input on open
  useEffect(() => {
    if (isPaletteOpen) {
      setTimeout(() => {
        inputRef.current?.focus();
      }, 50);
    }
  }, [isPaletteOpen]);

  const handleSubmit = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    const query = command.trim();
    if (!query || isLoading) return;

    setIsLoading(true);
    setError(null);
    setAiResult(null);
    setSuccessNotice(null);

    try {
      const response = await editingApi.nlCommand({
        project_id: projectId,
        timeline_id: timelineId,
        command: query,
        apply: false,
      });

      const data = response.data;
      const operations = Array.isArray(data?.operations) ? data.operations : [];
      const jsonPatch = Array.isArray(data?.json_patch) ? data.json_patch : [];

      if (operations.length === 0 && jsonPatch.length === 0) {
        setAiResult(null);
        setError(
          data?.message ||
            `No timeline operations could be generated for "${query}". Try specifying speed, fade/crossfade, trim, or clip delete.`
        );
        return;
      }

      const explanation =
        data?.message ||
        (data?.intent?.intent_type
          ? `Intent: ${data.intent.intent_type}${
              data.intent.target_elements?.length ? ` on ${data.intent.target_elements.join(', ')}` : ''
            }.`
          : 'Proposed edits ready for confirmation.');

      const proposedChanges =
        operations.length > 0
          ? `Operations (${operations.length}): ${operations
              .map((op: any) => `${op.operation_type || op.type || 'edit'}`)
              .join(', ')}`
          : `JSON Patch (${jsonPatch.length} operation${jsonPatch.length === 1 ? '' : 's'})`;

      setAiResult({
        message: data?.message || proposedChanges,
        proposed_changes: proposedChanges,
        explanation,
        status: 'pending_confirmation',
        diff: jsonPatch,
        operations,
      });
    } catch (err: any) {
      console.error('NL command error:', err);
      const msg = err?.response?.data?.detail || err?.message || 'Failed to execute natural language command';
      setError(msg);
      setAiResult(null);
    } finally {
      setIsLoading(false);
    }
  };

  const handleConfirmChanges = async () => {
    if (!timelineId) {
      setError('Select or load a timeline before applying edits.');
      return;
    }
    const patchOps = Array.isArray(aiResult?.diff) ? aiResult.diff : [];
    const operations = Array.isArray(aiResult?.operations) ? aiResult.operations : [];
    if (patchOps.length === 0 && operations.length === 0) {
      setError('No pending edit operations to apply.');
      return;
    }

    setIsApplying(true);
    setError(null);
    try {
      // Send ALL operations (+ patch). Backend applies the patch as the
      // complete edit, or every operation sequentially when there is
      // no patch — previously only operations[0] ran.
      const primaryOp = operations[0] || {};
      const resp = await editingApi.applyEdit(
        projectId,
        timelineId,
        primaryOp.operation_type || 'move',
        {
          ...(primaryOp.parameters || {}),
          json_patch: patchOps,
          operations,
        },
        primaryOp.target_item_id || undefined
      );
      const applied = resp.data?.applied_count
        ?? (operations.length || patchOps.length);
      if (onTimelineRefresh) {
        await onTimelineRefresh();
      }
      setAiResult(null);
      setSuccessNotice(`${applied} edit(s) apply ho gaye.`);
    } catch (err: any) {
      setError(errorMessage(err, 'Failed to apply edit to timeline.'));
    } finally {
      setIsApplying(false);
    }
  };

  const handlePresetClick = (preset: string) => {
    setCommand(preset);
    inputRef.current?.focus();
  };

  return (
    <>
      {/* Floating Trigger button (visible when palette is closed) */}
      {!isPaletteOpen && (
        <button
          onClick={handleOpen}
          title="Open AI Command Bar (Ctrl+Space)"
          className="fixed bottom-6 right-6 z-40 flex items-center gap-2 px-3.5 py-2 rounded-full bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white font-medium text-xs shadow-lg hover:shadow-blue-500/25 transition-all transform hover:-translate-y-0.5 active:translate-y-0 border border-blue-400/30"
        >
          <Sparkles className="w-3.5 h-3.5 animate-pulse text-cyan-300" />
          <span>AI Command</span>
          <kbd className="hidden sm:inline-block px-1.5 py-0.5 text-[10px] bg-black/30 rounded border border-white/20 font-mono">
            Ctrl+Space
          </kbd>
        </button>
      )}

      {/* Palette Overlay Modal */}
      {isPaletteOpen && (
        <div className="fixed inset-0 z-50 flex items-start justify-center pt-20 px-4 bg-black/60 backdrop-blur-sm animate-in fade-in duration-150">
          {/* Backdrop dismiss click */}
          <div className="fixed inset-0 -z-10" onClick={handleClose} />

          <div
            ref={paletteRef}
            role="dialog"
            aria-modal="true"
            aria-label="AI command palette"
            className="w-full max-w-2xl bg-nle-panel border border-nle-border rounded-xl shadow-2xl overflow-hidden flex flex-col text-white"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Command Palette Header & Input */}
            <form onSubmit={handleSubmit} className="flex items-center px-4 py-3 border-b border-nle-border bg-nle-panelLight gap-3">
              <div className="p-1.5 rounded-lg bg-blue-600/20 text-blue-400 border border-blue-500/30">
                <Sparkles className="w-4 h-4" />
              </div>

              <input
                ref={inputRef}
                aria-label="AI editing command"
                type="text"
                value={command}
                onChange={(e) => setCommand(e.target.value)}
                placeholder="Try: 'Make first 20 seconds faster' or 'Add crossfade between clips 1 and 2'"
                className="flex-1 bg-transparent border-none text-sm text-white placeholder-gray-400 focus:outline-none focus:ring-0"
              />

              {command && (
                <button
                  type="button"
                  aria-label="Clear command"
                  onClick={() => setCommand('')}
                  className="text-gray-400 hover:text-white p-1"
                >
                  <X className="w-4 h-4" />
                </button>
              )}

              <button
                type="submit"
                disabled={!command.trim() || isLoading}
                className="px-3 py-1.5 bg-blue-600 hover:bg-blue-500 disabled:bg-nle-border text-white text-xs font-semibold rounded-md transition-colors flex items-center gap-1.5"
              >
                {isLoading ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <>
                    <span>Run</span>
                    <ArrowRight className="w-3 h-3" />
                  </>
                )}
              </button>

              <button
                type="button"
                onClick={handleClose}
                className="text-gray-400 hover:text-white p-1 border-l border-nle-border pl-2"
                title="Close (Esc)" aria-label="Close (Esc)"
              >
                <X className="w-4 h-4" />
              </button>
            </form>

            {/* Content Body */}
            <div className="p-4 flex flex-col gap-3 max-h-[70vh] overflow-y-auto">
              {/* Presets suggestions when no AI response yet */}
              {!aiResult && !isLoading && (
                <div>
                  <div className="text-[11px] uppercase tracking-wider text-nle-textMuted font-semibold mb-2 flex items-center gap-1">
                    <Sliders className="w-3 h-3" />
                    Suggested AI Commands
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {PRESET_PROMPTS.map((preset, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => handlePresetClick(preset)}
                        className="text-xs px-2.5 py-1 rounded bg-nle-panelLight hover:bg-nle-border text-gray-300 hover:text-white border border-nle-border transition-colors text-left"
                      >
                        {preset}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Loading State */}
              {isLoading && (
                <div className="py-8 flex flex-col items-center justify-center text-center gap-2 text-nle-textMuted">
                  <Loader2 className="w-7 h-7 animate-spin text-blue-500" />
                  <p className="text-sm font-medium text-gray-200">Analyzing natural language command...</p>
                  <p className="text-xs text-gray-400">Parsing timeline cuts, transitions, and pacing...</p>
                </div>
              )}

              {/* Error Notice with Retry Button */}
              {error && (
                <div className="p-3 rounded-lg bg-rose-900/30 border border-rose-600/50 text-rose-200 text-xs flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <AlertCircle className="w-4 h-4 shrink-0 text-rose-400" />
                    <span>{error}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleSubmit()}
                    className="px-2.5 py-1 bg-rose-800/60 hover:bg-rose-700 text-white rounded text-xs font-medium flex items-center gap-1 transition-colors shrink-0"
                  >
                    <RefreshCw className="w-3 h-3" />
                    <span>Retry</span>
                  </button>
                </div>
              )}

              {/* Success Notice */}
              {successNotice && (
                <div className="p-3 rounded-lg bg-emerald-900/30 border border-emerald-600/50 text-emerald-200 text-xs flex items-center gap-2">
                  <Check className="w-4 h-4 shrink-0 text-emerald-400" />
                  <span>{successNotice}</span>
                </div>
              )}

              {/* AI Response Preview & Confirmation */}
              {aiResult && !isLoading && !successNotice && (
                <div className="p-4 rounded-lg bg-nle-panelLight border border-blue-500/30 flex flex-col gap-3">
                  <div className="flex items-center gap-2 text-blue-400 text-xs font-semibold">
                    <Sparkles className="w-3.5 h-3.5" />
                    <span>AI PROPOSED TIMELINE CHANGES</span>
                  </div>

                  <div className="text-sm text-gray-100 font-medium leading-relaxed bg-nle-bg p-3 rounded border border-nle-border">
                    {aiResult.proposed_changes}
                  </div>

                  {aiResult.explanation && (
                    <div className="text-xs text-nle-textMuted leading-normal">
                      {aiResult.explanation}
                    </div>
                  )}

                  <div className="flex items-center justify-end gap-2 pt-2 border-t border-nle-border">
                    <button
                      type="button"
                      onClick={() => setAiResult(null)}
                      className="px-3 py-1.5 rounded text-xs text-gray-300 hover:text-white hover:bg-nle-border transition-colors"
                    >
                      Cancel
                    </button>

                    <button
                      type="button"
                      onClick={handleConfirmChanges}
                      disabled={isApplying}
                      className="px-4 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white rounded text-xs font-semibold transition-colors flex items-center gap-1.5 shadow-sm shadow-emerald-900/30"
                    >
                      {isApplying ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Check className="w-3.5 h-3.5" />
                      )}
                      <span>Confirm Changes</span>
                    </button>
                  </div>
                </div>
              )}
            </div>

            {/* Footer Shortcut Helper */}
            <div className="px-4 py-2 bg-nle-panel border-t border-nle-border text-[11px] text-nle-textMuted flex items-center justify-between">
              <span>Press <kbd className="px-1 py-0.5 rounded bg-nle-panelLight border border-nle-border font-mono">Enter</kbd> to execute</span>
              <span>Press <kbd className="px-1 py-0.5 rounded bg-nle-panelLight border border-nle-border font-mono">Esc</kbd> to dismiss</span>
            </div>
          </div>
        </div>
      )}
    </>
  );
};
export default NLCommandBar;
