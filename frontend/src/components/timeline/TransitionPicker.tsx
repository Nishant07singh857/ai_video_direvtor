'use client';

import React, { useEffect, useState } from 'react';
import {
  Sparkles,
  Layers,
  ArrowLeft,
  ArrowRight,
  MoveLeft,
  MoveRight,
  X,
  Check,
  Loader2,
  Clock,
  LucideIcon,
} from 'lucide-react';
import { addTransition } from '@/lib/api';
import { useFocusTrap } from '@/lib/useFocusTrap';

export interface TransitionOption {
  id: string;
  name: string;
  type: string;
  description: string;
  icon: LucideIcon;
}

export const TRANSITION_OPTIONS: TransitionOption[] = [
  {
    id: 'fade',
    name: 'Fade',
    type: 'fade',
    description: 'Smooth fade to black/crossfade',
    icon: Sparkles,
  },
  {
    id: 'dissolve',
    name: 'Dissolve',
    type: 'dissolve',
    description: 'Classic cross-dissolve blend',
    icon: Layers,
  },
  {
    id: 'wipe_left',
    name: 'Wipe Left',
    type: 'wipe_left',
    description: 'Horizontal wipe to the left',
    icon: ArrowLeft,
  },
  {
    id: 'wipe_right',
    name: 'Wipe Right',
    type: 'wipe_right',
    description: 'Horizontal wipe to the right',
    icon: ArrowRight,
  },
  {
    id: 'slide_left',
    name: 'Slide Left',
    type: 'slide_left',
    description: 'Incoming clip slides from right',
    icon: MoveLeft,
  },
  {
    id: 'slide_right',
    name: 'Slide Right',
    type: 'slide_right',
    description: 'Incoming clip slides from left',
    icon: MoveRight,
  },
];

export interface TransitionPickerProps {
  clipId: string;
  nextClipId: string;
  isOpen: boolean;
  onClose: () => void;
  onApplied: (transition: { type: string; duration: number }) => void;
  currentTransition?: { type: string; duration: number } | null;
}

export const TransitionPicker: React.FC<TransitionPickerProps> = ({
  clipId,
  nextClipId,
  isOpen,
  onClose,
  onApplied,
  currentTransition,
}) => {
  const [duration, setDuration] = useState<number>(
    currentTransition?.duration || 1.0
  );
  const [isApplying, setIsApplying] = useState(false);
  const [selectedType, setSelectedType] = useState<string | null>(
    currentTransition?.type || null
  );
  const [error, setError] = useState<string | null>(null);
  const modalRef = useFocusTrap(isOpen);

  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const handleApply = async (type: string) => {
    setSelectedType(type);
    setIsApplying(true);
    setError(null);

    try {
      await addTransition(clipId, nextClipId, type, duration);
      onApplied({ type, duration });
      onClose();
    } catch (err: any) {
      console.error('Failed to add transition:', err);
      setError(err?.response?.data?.detail || err?.message || 'Failed to apply transition');
    } finally {
      setIsApplying(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-xs p-4 animate-in fade-in duration-100"
      onClick={onClose}
    >
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="transition-picker-title"
        className="w-full max-w-md bg-nle-panel border border-nle-border rounded-xl shadow-2xl overflow-hidden flex flex-col text-white"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 border-b border-nle-border bg-nle-panelLight">
          <div className="flex items-center gap-2">
            <div className="p-1.5 rounded-md bg-blue-600/20 text-blue-400 border border-blue-500/30">
              <Layers size={14} />
            </div>
            <div>
              <h3 id="transition-picker-title" className="text-xs font-bold uppercase tracking-wider text-gray-200">
                Add Transition
              </h3>
              <p className="text-[10px] text-nle-textMuted">
                Connect Clip #{clipId.slice(0, 6)} &rarr; Clip #{nextClipId.slice(0, 6)}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="text-gray-400 hover:text-white p-1 rounded hover:bg-white/10 transition-colors"
            title="Close" aria-label="Close"
          >
            <X size={14} />
          </button>
        </div>

        {/* Content */}
        <div className="p-4 flex flex-col gap-4">
          {/* Duration Selector */}
          <div className="flex items-center justify-between bg-nle-bg p-2.5 rounded-lg border border-nle-border">
            <div className="flex items-center gap-2 text-xs text-gray-300">
              <Clock size={13} className="text-blue-400" />
              <span>Duration</span>
            </div>
            <div className="flex items-center gap-1.5">
              {[0.5, 1.0, 1.5, 2.0].map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setDuration(d)}
                  className={`px-2 py-0.5 rounded text-[11px] font-mono transition-colors ${
                    duration === d
                      ? 'bg-blue-600 text-white font-bold'
                      : 'bg-nle-panelLight hover:bg-nle-border text-gray-300'
                  }`}
                >
                  {d}s
                </button>
              ))}
            </div>
          </div>

          {/* Transition Cards Grid */}
          <div className="grid grid-cols-2 gap-2">
            {TRANSITION_OPTIONS.map((opt) => {
              const Icon = opt.icon;
              const isSelected = selectedType === opt.type;
              return (
                <button
                  key={opt.id}
                  type="button"
                  disabled={isApplying}
                  onClick={() => handleApply(opt.type)}
                  className={`p-3 rounded-lg border text-left transition-all flex flex-col gap-1.5 group relative ${
                    isSelected
                      ? 'border-blue-500 bg-blue-950/40 text-white shadow-sm'
                      : 'border-nle-border bg-nle-bg hover:bg-nle-panelLight hover:border-gray-500 text-gray-200'
                  }`}
                >
                  <div className="flex items-center justify-between w-full">
                    <div className="p-1 rounded bg-blue-500/10 text-blue-400 group-hover:text-blue-300">
                      <Icon size={14} />
                    </div>
                    {isSelected && (
                      <Check size={13} className="text-blue-400" />
                    )}
                  </div>
                  <div>
                    <span className="text-xs font-semibold block">{opt.name}</span>
                    <span className="text-[10px] text-nle-textMuted line-clamp-1">
                      {opt.description}
                    </span>
                  </div>
                </button>
              );
            })}
          </div>

          {/* Status / Error */}
          {isApplying && (
            <div className="flex items-center justify-center gap-2 py-2 text-xs text-blue-400">
              <Loader2 size={14} className="animate-spin" />
              <span>Applying transition effect...</span>
            </div>
          )}

          {error && (
            <div className="p-2.5 rounded bg-rose-950/50 border border-rose-600/50 text-rose-200 text-xs">
              {error}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="px-4 py-2.5 bg-nle-panel border-t border-nle-border flex justify-end gap-2 text-xs">
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded hover:bg-nle-panelLight text-gray-300 hover:text-white transition-colors"
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
};
