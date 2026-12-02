import React, { useState, useEffect } from 'react';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { interchangeApi } from '@/lib/api';

interface ExportInterchangeModalProps {
  isOpen: boolean;
  onClose: () => void;
  timelineId?: string;
  onExport?: (format: string) => void;
}

export const ExportInterchangeModal: React.FC<ExportInterchangeModalProps> = ({
  isOpen,
  onClose,
  timelineId,
  onExport,
}) => {
  const [format, setFormat] = useState('fcpxml');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [successMsg, setSuccessMsg] = useState('');
  const modalRef = useFocusTrap(isOpen);

  useEffect(() => {
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    if (isOpen) {
      document.addEventListener('keydown', handleEscape);
      setError('');
      setSuccessMsg('');
    }
    return () => document.removeEventListener('keydown', handleEscape);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const handleExport = async () => {
    setError('');
    setSuccessMsg('');
    if (timelineId) {
      setBusy(true);
      try {
        const res = await interchangeApi.exportTimeline(timelineId, format);
        const blob = new Blob([res.content], { type: res.mime_type || 'text/plain' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = res.filename || `timeline.${format}`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        setSuccessMsg(`Downloaded ${res.filename}`);
      } catch (err: any) {
        setError(err?.response?.data?.detail || err?.message || 'Interchange export failed.');
      } finally {
        setBusy(false);
      }
    }
    onExport?.(format);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black bg-opacity-70" onClick={onClose}>
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="interchange-modal-title"
        className="bg-neutral-900 border border-neutral-700 rounded-lg shadow-xl w-96 p-6 text-neutral-200"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id="interchange-modal-title" className="text-xl font-semibold text-white mb-4">
          Export Timeline Interchange
        </h2>

        <div className="mb-5">
          <label className="block text-sm font-medium mb-2" htmlFor="format-select">
            Industry NLE Format
          </label>
          <select
            id="format-select"
            value={format}
            onChange={(e) => setFormat(e.target.value)}
            className="w-full bg-neutral-800 border border-neutral-700 rounded p-2 text-sm text-white focus:outline-none focus:border-blue-500"
          >
            <option value="fcpxml">Final Cut Pro FCPXML (.fcpxml)</option>
            <option value="xmeml">Premiere Pro XMEML (.xml)</option>
            <option value="edl">CMX 3600 EDL (.edl)</option>
            <option value="otio">OpenTimelineIO (.otio)</option>
          </select>
        </div>

        {error && <p className="text-xs text-rose-400 mb-3">{error}</p>}
        {successMsg && <p className="text-xs text-emerald-400 mb-3">{successMsg}</p>}

        <div className="flex justify-end gap-3">
          <button
            onClick={onClose}
            className="px-4 py-2 rounded text-sm bg-neutral-800 hover:bg-neutral-700 text-neutral-300 transition-colors"
          >
            Close
          </button>
          <button
            onClick={() => void handleExport()}
            disabled={busy || !timelineId}
            className="px-4 py-2 rounded text-sm bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white font-medium transition-colors"
          >
            {busy ? 'Exporting…' : 'Export'}
          </button>
        </div>
      </div>
    </div>
  );
};
