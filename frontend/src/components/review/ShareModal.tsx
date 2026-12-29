import React, { useState, useEffect, useCallback } from 'react';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { errorMessage, reviewLinksApi } from '@/lib/api';

interface ShareModalProps {
  isOpen: boolean;
  onClose: () => void;
  projectId?: string;
}

export const ShareModal: React.FC<ShareModalProps> = ({ isOpen, onClose, projectId }) => {
  const [password, setPassword] = useState('');
  const [expiryHours, setExpiryHours] = useState(168);
  const [links, setLinks] = useState<any[]>([]);
  const [latestUrl, setLatestUrl] = useState('');
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const modalRef = useFocusTrap(isOpen);

  const loadLinks = useCallback(async () => {
    if (!projectId) return;
    try {
      const res = await reviewLinksApi.list(projectId);
      setLinks(res?.links || []);
    } catch (e) {
      setError(errorMessage(e, 'Review links load nahi hue — ye khaali list nahi hai'));
    }
  }, [projectId]);

  useEffect(() => {
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    if (isOpen) {
      document.addEventListener('keydown', handleEscape);
      void loadLinks();
    }
    return () => document.removeEventListener('keydown', handleEscape);
  }, [isOpen, onClose, loadLinks]);

  if (!isOpen) return null;

  // Share the public review portal page on this frontend's origin
  // (/review/[token]), not the backend JSON endpoint.
  const formatUrl = (token: string) => {
    if (typeof window === 'undefined') return `/review/${token}`;
    return `${window.location.origin}/review/${token}`;
  };

  const handleGenerateLink = async () => {
    if (!projectId) return;
    setBusy(true);
    setError('');
    try {
      const created = await reviewLinksApi.create(projectId, {
        password: password.trim() || undefined,
        expires_in_hours: expiryHours,
      });
      setLatestUrl(formatUrl(created.token || created.id));
      setPassword('');
      await loadLinks();
    } catch (err: any) {
      setError(errorMessage(err, 'Review link nahi bana'));
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (linkId: string) => {
    if (!projectId) return;
    if (!window.confirm('Ye review link band kar dein? Client isse video nahi dekh payega.')) return;
    setError('');
    try {
      await reviewLinksApi.revoke(projectId, linkId);
      await loadLinks();
    } catch (e) {
      setError(errorMessage(e, 'Link revoke nahi hua'));
    }
  };

  const handleCopy = async (url: string, id: string) => {
    try {
      await navigator.clipboard.writeText(url);
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1500);
    } catch {
      setError('Copy nahi hua — link select karke manually copy karo.');
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm" onClick={onClose}>
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="share-modal-title"
        className="bg-gray-900 border border-gray-700 rounded-lg shadow-xl w-full max-w-md p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex justify-between items-center mb-5">
          <h2 id="share-modal-title" className="text-xl font-semibold text-gray-100">
            Share for Client Review
          </h2>
          <button
            onClick={onClose}
            className="text-gray-400 hover:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500 rounded"
            aria-label="Close modal"
          >
            ✕
          </button>
        </div>

        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-gray-400 mb-1">Password (Optional)</label>
              <input aria-label="Password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Optional password"
                className="w-full bg-gray-800 border border-gray-700 rounded-md p-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-gray-400 mb-1">Expires (Hours)</label>
              <input aria-label="Expires"
                type="number"
                min={1}
                max={8760}
                value={expiryHours}
                onChange={(e) => setExpiryHours(Number(e.target.value) || 168)}
                className="w-full bg-gray-800 border border-gray-700 rounded-md p-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>

          {error && <p className="text-xs text-rose-400">{error}</p>}

          <button
            onClick={() => void handleGenerateLink()}
            disabled={busy || !projectId}
            className="w-full bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white font-medium py-2 px-4 rounded-md transition-colors text-sm"
          >
            {busy ? 'Creating Link…' : 'Generate Persistent Review Link'}
          </button>

          {latestUrl && (
            <div className="p-3 bg-gray-800 border border-emerald-700/50 rounded-md flex items-center justify-between">
              <span className="text-xs text-emerald-300 truncate mr-2">{latestUrl}</span>
              <button
                onClick={() => void handleCopy(latestUrl, 'latest')}
                className="text-blue-400 hover:text-blue-300 text-xs font-medium flex-shrink-0"
              >
                {copiedId === 'latest' ? 'Copied' : 'Copy'}
              </button>
            </div>
          )}

          {links.length > 0 && (
            <div className="border-t border-gray-800 pt-3 space-y-2 max-h-40 overflow-y-auto">
              <div className="text-xs font-medium text-gray-400">Active Review Links ({links.length})</div>
              {links.map((lk) => {
                const full = formatUrl(lk.token || lk.id);
                return (
                  <div key={lk.id} className="flex items-center justify-between text-xs bg-gray-800/70 p-2 rounded">
                    <div className="truncate mr-2 text-gray-300">
                      {lk.has_password ? '🔒 ' : ''}
                      {lk.token.slice(0, 8)}…
                    </div>
                    <div className="flex items-center gap-2 flex-shrink-0">
                      <button
                        onClick={() => void handleCopy(full, lk.id)}
                        className="text-blue-400 hover:text-blue-300"
                      >
                        {copiedId === lk.id ? 'Copied' : 'Copy'}
                      </button>
                      <button
                        onClick={() => void handleRevoke(lk.id)}
                        className="text-rose-400 hover:text-rose-300"
                      >
                        Revoke
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
