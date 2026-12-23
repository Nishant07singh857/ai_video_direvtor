'use client';

import { useCallback, useEffect, useState } from 'react';
import {
  reviewPortalApi,
  ReviewDecision,
  ReviewPortalData,
} from '@/lib/api';

type PortalState =
  | { kind: 'loading' }
  | { kind: 'password' }
  | { kind: 'expired' }
  | { kind: 'not-found' }
  | { kind: 'error'; message: string }
  | { kind: 'ready'; data: ReviewPortalData };

const DECISIONS: { value: ReviewDecision; label: string }[] = [
  { value: 'pending', label: 'Comment only' },
  { value: 'approved', label: 'Approve' },
  { value: 'needs_revision', label: 'Needs revision' },
  { value: 'rejected', label: 'Reject' },
];

export default function ReviewPortalPage({ params }: { params: { token: string } }) {
  const { token } = params;
  const [state, setState] = useState<PortalState>({ kind: 'loading' });
  const [password, setPassword] = useState('');
  const [passwordError, setPasswordError] = useState('');
  const [feedback, setFeedback] = useState('');
  const [timestamp, setTimestamp] = useState('0');
  const [decision, setDecision] = useState<ReviewDecision>('pending');
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState('');
  const [submitOk, setSubmitOk] = useState(false);

  const load = useCallback(
    async (pwd?: string) => {
      try {
        const res = await reviewPortalApi.get(token, pwd || undefined);
        if (res.status === 401) {
          setState({ kind: 'password' });
          if (pwd) setPasswordError('Incorrect password. Please try again.');
          return;
        }
        if (res.status === 410) {
          setState({ kind: 'expired' });
          return;
        }
        if (res.status === 404 || res.status === 400) {
          setState({ kind: 'not-found' });
          return;
        }
        if (!res.ok) {
          setState({ kind: 'error', message: `Review portal failed to load (${res.status}).` });
          return;
        }
        const data = (await res.json()) as ReviewPortalData;
        setPasswordError('');
        setState({ kind: 'ready', data });
      } catch {
        setState({
          kind: 'error',
          message: 'Could not reach the review service. Check your connection and reload.',
        });
      }
    },
    [token]
  );

  useEffect(() => {
    void load();
  }, [load]);

  async function handlePasswordSubmit(e: React.FormEvent) {
    e.preventDefault();
    setPasswordError('');
    await load(password);
  }

  async function handleFeedbackSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (state.kind !== 'ready' || !feedback.trim()) return;
    setSubmitting(true);
    setSubmitError('');
    setSubmitOk(false);
    try {
      const res = await reviewPortalApi.submitFeedback(token, {
        text: feedback.trim(),
        timestamp_seconds: Math.max(0, Number(timestamp) || 0),
        decision,
        password: password || undefined,
      });
      if (res.status === 401) {
        setState({ kind: 'password' });
        setPasswordError('This review link is password protected.');
        return;
      }
      if (res.status === 410) {
        setState({ kind: 'expired' });
        return;
      }
      if (!res.ok) {
        let detail = '';
        try {
          detail = (await res.json())?.detail || '';
        } catch {
          // ignore non-JSON error bodies
        }
        setSubmitError(detail || `Feedback failed to send (${res.status}).`);
        return;
      }
      const created = await res.json();
      setState({
        kind: 'ready',
        data: { ...state.data, comments: [...state.data.comments, created] },
      });
      setFeedback('');
      setSubmitOk(true);
    } catch {
      setSubmitError('Could not reach the review service. Your feedback was not sent.');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main id="main-content" className="min-h-screen bg-gray-950 px-4 py-10 text-gray-100">
      <div className="mx-auto w-full max-w-2xl">
        <p className="text-xs font-semibold uppercase tracking-widest text-gray-400">
          AI Video Director · Client review
        </p>

        {state.kind === 'loading' && (
          <p className="mt-8 text-sm text-gray-300">Loading review…</p>
        )}

        {state.kind === 'password' && (
          <form onSubmit={handlePasswordSubmit} className="mt-8 space-y-4">
            <h1 className="text-2xl font-bold">Password required</h1>
            <p className="text-sm text-gray-300">
              This review link is password protected. Enter the password shared with you.
            </p>
            {passwordError && <p className="text-sm text-rose-400">{passwordError}</p>}
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Review password"
              aria-label="Review password"
              className="w-full rounded-md border border-gray-700 bg-gray-900 p-2 text-sm focus:border-blue-500 focus:outline-none"
            />
            <button
              type="submit"
              className="rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
            >
              Open review
            </button>
          </form>
        )}

        {state.kind === 'expired' && (
          <div className="mt-8">
            <h1 className="text-2xl font-bold">This review link has expired</h1>
            <p className="mt-2 text-sm text-gray-300">
              Ask the project owner to generate a new review link.
            </p>
          </div>
        )}

        {state.kind === 'not-found' && (
          <div className="mt-8">
            <h1 className="text-2xl font-bold">Review link not found</h1>
            <p className="mt-2 text-sm text-gray-300">
              This link may have been revoked. Ask the project owner for a new one.
            </p>
          </div>
        )}

        {state.kind === 'error' && (
          <div className="mt-8">
            <h1 className="text-2xl font-bold">Something went wrong</h1>
            <p className="mt-2 text-sm text-rose-400">{state.message}</p>
          </div>
        )}

        {state.kind === 'ready' && (
          <div className="mt-8 space-y-8">
            <header>
              <h1 className="text-2xl font-bold">{state.data.project.name}</h1>
              <p className="mt-1 text-sm text-gray-400">
                {state.data.timeline
                  ? `Timeline v${state.data.timeline.version_number} · ${state.data.timeline.total_duration.toFixed(1)}s`
                  : 'No timeline has been created for this project yet.'}
              </p>
            </header>

            <section>
              <h2 className="text-base font-semibold">
                Feedback ({state.data.comments.length})
              </h2>
              {state.data.comments.length === 0 ? (
                <p className="mt-2 text-sm text-gray-400">No feedback yet.</p>
              ) : (
                <ul className="mt-3 space-y-3">
                  {state.data.comments.map((comment) => (
                    <li
                      key={comment.id}
                      className="rounded-md border border-gray-800 bg-gray-900 p-3"
                    >
                      <p className="text-sm">{comment.text}</p>
                      <p className="mt-1 text-xs text-gray-400">
                        at {comment.timestamp_seconds.toFixed(1)}s · {comment.status} ·{' '}
                        {new Date(comment.created_at).toLocaleString()}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <form onSubmit={handleFeedbackSubmit} className="space-y-3">
              <h2 className="text-base font-semibold">Leave feedback</h2>
              {submitError && <p className="text-sm text-rose-400">{submitError}</p>}
              {submitOk && (
                <p className="text-sm text-emerald-400">Feedback sent. Thank you.</p>
              )}
              <textarea
                required
                value={feedback}
                onChange={(e) => setFeedback(e.target.value)}
                placeholder="Your feedback for the editor…"
                aria-label="Feedback"
                rows={4}
                maxLength={2000}
                className="w-full rounded-md border border-gray-700 bg-gray-900 p-2 text-sm focus:border-blue-500 focus:outline-none"
              />
              <div className="flex flex-wrap gap-3">
                <label className="text-sm text-gray-300">
                  Timestamp (seconds)
                  <input
                    type="number"
                    min={0}
                    step="0.1"
                    value={timestamp}
                    onChange={(e) => setTimestamp(e.target.value)}
                    className="ml-2 w-24 rounded-md border border-gray-700 bg-gray-900 p-2 text-sm focus:border-blue-500 focus:outline-none"
                  />
                </label>
                <label className="text-sm text-gray-300">
                  Decision
                  <select
                    value={decision}
                    onChange={(e) => setDecision(e.target.value as ReviewDecision)}
                    className="ml-2 rounded-md border border-gray-700 bg-gray-900 p-2 text-sm focus:border-blue-500 focus:outline-none"
                  >
                    {DECISIONS.map((d) => (
                      <option key={d.value} value={d.value}>
                        {d.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <button
                type="submit"
                disabled={submitting || !feedback.trim()}
                className="rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
              >
                {submitting ? 'Sending…' : 'Send feedback'}
              </button>
            </form>
          </div>
        )}
      </div>
    </main>
  );
}
