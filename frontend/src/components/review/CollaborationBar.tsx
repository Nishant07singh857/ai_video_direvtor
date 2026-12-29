'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Lock, Shield, Trash2, Unlock, UserPlus, Users } from 'lucide-react';
import { errorMessage, getApiBaseUrl, nleAdvancedApi } from '@/lib/api';

interface CollaborationBarProps {
  projectId: string;
  timelineId?: string;
}

export const CollaborationBar: React.FC<CollaborationBarProps> = ({ projectId, timelineId }) => {
  const [locked, setLocked] = useState(false);
  const [lockedBy, setLockedBy] = useState<string | null>(null);
  const [peers, setPeers] = useState<number | null>(null);
  const [role, setRole] = useState<string>('…');
  const [stateError, setStateError] = useState('');
  const [wsDown, setWsDown] = useState(false);
  const [canManage, setCanManage] = useState(false);
  const [canEdit, setCanEdit] = useState(true);
  const [membersOpen, setMembersOpen] = useState(false);
  const [members, setMembers] = useState<any[]>([]);
  const [inviteEmail, setInviteEmail] = useState('');
  const [inviteRole, setInviteRole] = useState<'admin' | 'editor' | 'reviewer' | 'viewer'>('editor');
  const [teamMsg, setTeamMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const [lastEvent, setLastEvent] = useState('');
  const wsRef = useRef<WebSocket | null>(null);

  const syncTeamState = useCallback(async () => {
    try {
      const [perm, mems] = await Promise.all([
        nleAdvancedApi.getProjectPermissions(projectId),
        nleAdvancedApi.listProjectMembers(projectId),
      ]);
      if (perm?.role) {
        setRole(perm.role);
        setCanManage(Boolean(perm.can_manage_members));
        setCanEdit(Boolean(perm.can_edit));
      }
      setMembers(mems?.members || []);
      setStateError('');
    } catch (e) {
      // Unknown permissions must not render as fake owner/can-edit.
      setRole('unknown');
      setStateError(errorMessage(e, 'Team state load nahi hua'));
    }
  }, [projectId]);

  const syncLock = useCallback(async () => {
    if (!timelineId) return;
    try {
      const status = await nleAdvancedApi.getLock(timelineId);
      setLocked(Boolean(status?.locked));
      setLockedBy(status?.locked_by || null);
    } catch (e) {
      setStateError(errorMessage(e, 'Lock state load nahi hua'));
    }
  }, [timelineId]);

  useEffect(() => {
    void syncLock();
    void syncTeamState();
  }, [syncLock, syncTeamState]);

  useEffect(() => {
    if (!projectId || typeof window === 'undefined') return;

    const apiBase = getApiBaseUrl().replace(/\/$/, '');
    const wsOrigin = apiBase.startsWith('http')
      ? apiBase.replace(/^http/i, 'ws')
      : `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}${apiBase}`;
    const url = `${wsOrigin}/collaboration/ws/projects/${projectId}`;

    let ws: WebSocket | null = null;
    let closed = false;
    let retry = 0;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const connect = () => {
    try {
      ws = new WebSocket(url);
      wsRef.current = ws;
      ws.onopen = () => { retry = 0; setWsDown(false); };
      ws.onclose = () => {
        if (closed) return;
        setWsDown(true);
        setPeers(null);
        retry += 1;
        timer = setTimeout(connect, Math.min(30000, 1000 * 2 ** retry));
      };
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
          // malformed event: ignore payload, keep socket
        }
      };
    } catch {
      setWsDown(true);
    }
    };
    connect();

    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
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
      setStateError('');
    } catch (e) {
      setStateError(errorMessage(e, 'Lock change nahi hua'));
      void syncLock();
    } finally {
      setBusy(false);
    }
  };

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!inviteEmail.trim()) return;
    setBusy(true);
    setTeamMsg('');
    try {
      await nleAdvancedApi.inviteProjectMember(projectId, inviteEmail.trim(), inviteRole);
      setInviteEmail('');
      setTeamMsg('Collaborator added');
      await syncTeamState();
    } catch (err: any) {
      setTeamMsg(errorMessage(err, 'Invite fail hua'));
    } finally {
      setBusy(false);
    }
  };

  const handleRemoveMember = async (memberUserId: string, label: string) => {
    if (!window.confirm(`${label} ko team se hatayein?`)) return;
    setBusy(true);
    try {
      await nleAdvancedApi.removeProjectMember(projectId, memberUserId);
      await syncTeamState();
    } catch (e) {
      setTeamMsg(errorMessage(e, 'Member remove nahi hua'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="relative flex items-center gap-2 text-[11px]">
      <span className="inline-flex items-center gap-1 director-muted" title="Connected collaboration peers">
        <Users size={12} /> {peers === null ? '—' : peers} online
      </span>
      <span
        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-[#18202c] border border-[#2a3442] text-[10px] uppercase tracking-wide"
        title={`Your project role: ${role}`}
      >
        <Shield size={10} /> {role}
      </span>
      <button
        type="button"
        onClick={() => setMembersOpen((v) => !v)}
        className="director-btn"
        title="Team & ACL Permissions"
      >
        <UserPlus size={12} /> Team ({members.length})
      </button>
      {timelineId && canEdit && (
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
      {wsDown && <span className="text-[10px] text-amber-300">live connection dobara jud raha hai…</span>}
      {stateError && <span role="alert" className="text-[10px] text-rose-300">{stateError}</span>}

      {membersOpen && (
        <div className="absolute right-0 top-full mt-2 w-80 z-40 rounded-lg border border-[#2a3442] bg-[#121822] p-3 shadow-xl space-y-2">
          <div className="flex items-center justify-between font-semibold text-xs">
            <span>Workspace Team &amp; ACLs</span>
            <button type="button" className="director-muted hover:text-white" onClick={() => setMembersOpen(false)}>
              ✕
            </button>
          </div>
          <div className="space-y-1 max-h-36 overflow-y-auto">
            {members.map((m) => (
              <div key={m.user_id} className="flex items-center justify-between bg-[#0c1118] px-2 py-1 rounded">
                <div className="truncate mr-2">
                  <div className="truncate font-medium">{m.full_name || m.email}</div>
                  <div className="text-[10px] director-muted truncate">{m.email}</div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <span className="text-[10px] uppercase px-1.5 py-0.5 rounded bg-[#1b2432]">{m.role}</span>
                  {canManage && m.role !== 'owner' && (
                    <button
                      type="button"
                      onClick={() => void handleRemoveMember(m.user_id, m.full_name || m.email)}
                      className="text-rose-400 hover:text-rose-300"
                      title="Remove collaborator"
                    >
                      <Trash2 size={11} />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
          {canManage && (
            <form onSubmit={(e) => void handleInvite(e)} className="pt-2 border-t border-[#222c3a] space-y-1.5">
              <div className="flex gap-1.5">
                <input
                  type="email"
                  required
                  aria-label="Invite by email" placeholder="teammate@email.com"
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  className="director-input flex-1 text-[11px]"
                />
                <select
                  aria-label="Invite role" value={inviteRole}
                  onChange={(e) => setInviteRole(e.target.value as any)}
                  className="director-input text-[11px]"
                >
                  <option value="admin">Admin</option>
                  <option value="editor">Editor</option>
                  <option value="reviewer">Reviewer</option>
                  <option value="viewer">Viewer</option>
                </select>
              </div>
              <button type="submit" disabled={busy} className="director-btn primary w-full justify-center">
                Invite Collaborator
              </button>
              {teamMsg && <div className="text-[10px] director-muted">{teamMsg}</div>}
            </form>
          )}
        </div>
      )}
    </div>
  );
};
