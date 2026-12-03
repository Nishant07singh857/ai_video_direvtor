'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Lock, Unlock, Users } from 'lucide-react';
import { nleAdvancedApi } from '@/lib/api';

interface CollaborationBarProps {
  projectId: string;
  timelineId?: string;
}

export const CollaborationBar: React.FC<CollaborationBarProps> = ({ projectId, timelineId }) => {
  const [locked, setLocked] = useState(false);
  const [lockedBy, setLockedBy] = useState<string | null>(null);
  const [peers, setPeers] = useState(1);
  const [busy, setBusy] = useState(false);
  const [lastEvent, setLastEvent] = useState('');
  const wsRef = useRef<WebSocket | null>(null);

  const syncLock = useCallback(async () => {
    if (!timelineId) return;
    try {
      const status = await nleAdvancedApi.getLock(timelineId);
      setLocked(Boolean(status?.locked));
      setLockedBy(status?.locked_by || null);
    } catch {
      // ignore if offline
    }
  }, [timelineId]);

  useEffect(() => {
    void syncLock();
  }, [syncLock]);

  useEffect(() => {
    if (!projectId || typeof window === 'undefined') return;
    const token = localStorage.getItem('access_token');
    if (!token) return;

    const apiBase = process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000/api/v1';
    const wsBase = apiBase.replace(/^http/i, 'ws').replace(/\/$/, '');
    const url = `${wsBase}/collaboration/ws/projects/${projectId}?token=${encodeURIComponent(token)}`;

    let ws: WebSocket | null = null;
    try {
      ws = new WebSocket(url);
      wsRef.current = ws;
      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (typeof msg.online_peers === 'number') setPeers(Math.max(1, msg.online_peers));
          if (msg.type === 'lock') {
            setLocked(Boolean(msg.locked));
            setLockedBy(msg.user_id || null);
            setLastEvent(msg.locked ? 'Timeline locked' : 'Timeline unlocked');
          }
        } catch {
          // ignore malformed event
        }
      };
    } catch {
      // ignore ws init failure
    }

    return () => {
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
        ws.close();
      }
      wsRef.current = null;
    };
  }, [projectId]);

  const toggleLock = async () => {
    if (!timelineId) return;
    setBusy(true);
    try {
      if (locked) {
        await nleAdvancedApi.releaseLock(timelineId);
        setLocked(false);
        setLockedBy(null);
        wsRef.current?.send(JSON.stringify({ type: 'lock', locked: false, timeline_id: timelineId }));
      } else {
        const res: any = await nleAdvancedApi.acquireLock(timelineId);
        setLocked(true);
        setLockedBy(res?.locked_by || 'you');
        wsRef.current?.send(JSON.stringify({ type: 'lock', locked: true, timeline_id: timelineId }));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex items-center gap-3 text-[11px]">
      <span className="inline-flex items-center gap-1 director-muted" title="Connected collaboration peers">
        <Users size={12} /> {peers} online
      </span>
      {timelineId && (
        <button
          onClick={() => void toggleLock()}
          disabled={busy}
          className="director-btn"
          title={locked ? `Locked (${lockedBy?.slice(0, 6) || 'active'}) — click to release` : 'Acquire exclusive timeline edit lock'}
        >
          {locked ? <Lock size={12} className="text-amber-400" /> : <Unlock size={12} />}
          {locked ? 'Locked' : 'Lock Track'}
        </button>
      )}
      {lastEvent && <span className="text-[10px] director-muted">{lastEvent}</span>}
    </div>
  );
};
