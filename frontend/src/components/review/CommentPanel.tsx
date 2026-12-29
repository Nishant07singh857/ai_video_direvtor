'use client';
import React, { useState, useEffect, useCallback, useRef } from 'react';
import { api, errorMessage } from '@/lib/api';

interface Comment {
  id: string;
  author: string;
  timestamp_seconds: number;
  text: string;
  created_at: string;
}

interface CommentPanelProps {
  projectId: string;
  /** Current playhead position in seconds — stamped on new comments */
  currentTime?: number;
  /** Seek callback when user clicks a comment's timestamp */
  onSeek?: (seconds: number) => void;
}

const formatTimecode = (secs: number) => {
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  const s = Math.floor(secs % 60);
  return h > 0
    ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
    : `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
};

export const CommentPanel: React.FC<CommentPanelProps> = ({
  projectId,
  currentTime = 0,
  onSeek,
}) => {
  const [comments, setComments] = useState<Comment[]>([]);
  const [loading, setLoading] = useState(false);
  const [posting, setPosting] = useState(false);
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  const fetchComments = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setLoadError(null);
    try {
      const res = await api.get(`/collaboration/projects/${projectId}/comments`);
      setComments(res.data as Comment[]);
    } catch (e) {
      // A failed load is NOT "no comments yet".
      setLoadError(errorMessage(e, 'Comments load nahi hue'));
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => { fetchComments(); }, [fetchComments]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [comments.length]);

  const handlePost = async () => {
    if (!text.trim()) return;
    setPosting(true);
    setError(null);
    try {
      const res = await api.post(`/collaboration/projects/${projectId}/comments`, {
        text: text.trim(),
        timestamp_seconds: currentTime,
      });
      setComments(prev => [...prev, res.data as Comment]);
      setText('');
    } catch (e) {
      setError(errorMessage(e, 'Comment post nahi hua'));
    } finally {
      setPosting(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) handlePost();
  };

  return (
    <div className="w-full max-w-72 h-full bg-gray-900 border-l border-gray-800 flex flex-col text-gray-200 text-sm">
      {/* Header */}
      <div className="p-3 border-b border-gray-800 flex items-center justify-between">
        <h2 className="font-semibold text-gray-100">Comments</h2>
        <span className="text-xs text-blue-400 font-mono bg-blue-900/20 px-2 py-0.5 rounded">
          @ {formatTimecode(currentTime)}
        </span>
      </div>

      {/* Thread */}
      <div className="flex-1 overflow-y-auto p-3 space-y-3">
        {loading && <p className="text-gray-400 text-xs text-center py-4">Loading…</p>}
        {!loading && loadError && (
          <div role="alert" className="text-center py-4 space-y-2">
            <p className="text-rose-300 text-xs">{loadError}</p>
            <button type="button" onClick={() => void fetchComments()}
              className="rounded bg-neutral-700 px-2.5 py-1 text-xs text-white">Dobara try karo</button>
          </div>
        )}
        {!loading && !loadError && comments.length === 0 && (
          <p className="text-gray-400 text-xs text-center py-4">
            No comments yet. Add the first one!
          </p>
        )}
        {comments.map(c => (
          <div key={c.id} className="bg-gray-800 rounded-md border border-gray-700 p-2.5">
            <div className="flex justify-between items-center mb-1">
              <span className="font-medium text-xs text-gray-300">{c.author ?? 'You'}</span>
              <button
                onClick={() => onSeek?.(c.timestamp_seconds)}
                className="text-xs text-blue-400 font-mono bg-blue-900/30 px-1.5 py-0.5 rounded hover:bg-blue-800/40 transition-colors"
                title="Jump to this time"
              >
                {formatTimecode(c.timestamp_seconds)}
              </button>
            </div>
            <p className="text-xs text-gray-400">{c.text}</p>
          </div>
        ))}
        <div ref={bottomRef} />
      </div>

      {/* Input */}
      <div className="p-3 border-t border-gray-800">
        {error && <p className="text-red-400 text-xs mb-1">{error}</p>}
        <textarea
          value={text}
          onChange={e => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          aria-label="Comment" placeholder={`Comment at ${formatTimecode(currentTime)}… (Ctrl+Enter to post)`}
          className="w-full bg-gray-800 border border-gray-700 rounded-md p-2 text-xs text-gray-200 focus:outline-none focus:border-blue-500 resize-none h-16"
        />
        <button
          onClick={handlePost}
          disabled={posting || !text.trim()}
          className="mt-1.5 w-full bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white font-medium py-1.5 px-4 rounded-md transition-colors text-xs"
        >
          {posting ? 'Posting…' : 'Post Comment'}
        </button>
      </div>
    </div>
  );
};
