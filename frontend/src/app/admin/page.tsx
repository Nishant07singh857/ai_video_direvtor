'use client';

import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import {
  Activity, ArrowLeft, ArchiveRestore, CheckCircle2, Cpu, Download,
  FolderArchive, Loader2, RefreshCw, ShieldCheck, Wrench,
} from 'lucide-react';
import { adminOpsApi, errorMessage, isForbidden, nleAdvancedApi, privacyApi } from '@/lib/api';
import { LogoutButton } from '@/components/LogoutButton';

const SUPERUSER_REQUIRED_MSG =
  'Superuser access required: this Operations Console is restricted to superuser accounts. ' +
  'Sign in with a superuser account to view system stats, queues, backups and recovery tools.';

function describeAdminError(err: unknown, fallback: string): string {
  return isForbidden(err) ? SUPERUSER_REQUIRED_MSG : errorMessage(err, fallback);
}

export default function AdminOperationsPage() {
  const [stats, setStats] = useState<any>(null);
  const [metrics, setMetrics] = useState<any>(null);
  const [caps, setCaps] = useState<any>(null);
  const [projects, setProjects] = useState<any[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState('');
  const [backups, setBackups] = useState<any[]>([]);
  const [backupsError, setBackupsError] = useState('');
  const [privacyError, setPrivacyError] = useState('');
  const [privacy, setPrivacy] = useState<any>(null);
  const [evalResult, setEvalResult] = useState<any>(null);
  const [queueInfo, setQueueInfo] = useState<any>(null);
  const [benchResult, setBenchResult] = useState<any>(null);
  const [statusMsg, setStatusMsg] = useState('');
  const [errorMsg, setErrorMsg] = useState('');
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState('');
  // Admin endpoints are superuser-gated (403 for regular users): show a
  // clear notice and disable admin actions instead of crashing/erroring.
  const [adminForbidden, setAdminForbidden] = useState(false);

  const loadBackups = useCallback(async (pid: string) => {
    if (!pid) return;
    try {
      const res = await adminOpsApi.listBackups(pid);
      setBackups(res?.backups || []);
      setBackupsError('');
    } catch (err) {
      setBackups([]);
      setBackupsError(describeAdminError(err, 'Backups load nahi hue'));
    }
  }, []);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErrorMsg('');
    try {
      // allSettled: a 403 from the superuser-gated admin endpoints must not
      // take down the non-admin panels (render caps, privacy) with it.
      const [s, m, c, p, pr, q] = await Promise.allSettled([
        adminOpsApi.stats(),
        adminOpsApi.metrics(),
        nleAdvancedApi.renderCapabilities(),
        adminOpsApi.projects(),
        privacyApi.getSettings(),
        adminOpsApi.queues(),
      ]);
      const adminResults = [s, m, p, q];
      const forbidden = adminResults.some(
        (r) => r.status === 'rejected' && isForbidden(r.reason)
      );
      setAdminForbidden(forbidden);
      if (s.status === 'fulfilled') setStats(s.value);
      if (m.status === 'fulfilled') setMetrics(m.value);
      if (c.status === 'fulfilled') setCaps(c.value);
      if (q.status === 'fulfilled') setQueueInfo(q.value);
      if (pr.status === 'fulfilled') { setPrivacy(pr.value); setPrivacyError(''); }
      else setPrivacyError(errorMessage(pr.reason, 'Privacy settings load nahi hui'));
      const list = p.status === 'fulfilled' ? p.value?.projects || [] : [];
      setProjects(list);
      const firstId = list[0]?.id || '';
      setSelectedProjectId((cur) => (list.some((p: any) => p.id === cur) ? cur : firstId));
      if (forbidden) {
        setErrorMsg(SUPERUSER_REQUIRED_MSG);
      } else {
        const firstError = [s, m, c, p, pr, q].find((r) => r.status === 'rejected');
        if (firstError && firstError.status === 'rejected') {
          setErrorMsg(
            errorMessage(firstError.reason, 'Sign in first to access Operations Console.')
          );
        }
      }
      if (firstId && !forbidden) {
        await loadBackups(firstId);
      }
    } finally {
      setLoading(false);
    }
  }, [loadBackups]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (selectedProjectId) void loadBackups(selectedProjectId);
  }, [selectedProjectId, loadBackups]);

  const handleRecover = async () => {
    if (!window.confirm('Stalled jobs recover karein aur orphan temp files delete karein?')) return;
    setBusyAction('recover');
    setStatusMsg('');
    try {
      const res = await adminOpsApi.recover(30);
      setStatusMsg(
        `Recovery complete: ${res.recovered_render_jobs} render + ${res.recovered_analysis_jobs} analysis jobs cleared, ${res.removed_files} orphan temp files removed.`
      );
      await loadAll();
    } catch (err) {
      if (isForbidden(err)) setAdminForbidden(true);
      setErrorMsg(describeAdminError(err, 'Recovery failed. Please try again.'));
    } finally {
      setBusyAction('');
    }
  };

  const handleBackup = async () => {
    if (!selectedProjectId) return;
    setBusyAction('backup');
    setStatusMsg('');
    try {
      const res = await adminOpsApi.backupProject(selectedProjectId);
      setStatusMsg(`Backup created: ${res.filename} (${res.timelines_backed_up} timelines)`);
      await loadBackups(selectedProjectId);
    } catch (err) {
      if (isForbidden(err)) setAdminForbidden(true);
      setErrorMsg(describeAdminError(err, 'Backup failed. Please try again.'));
    } finally {
      setBusyAction('');
    }
  };

  const handleRestore = async (filename: string) => {
    if (!selectedProjectId) return;
    if (!window.confirm(`${filename} se timelines restore karein? Current timelines ke saath naye versions judenge.`)) return;
    setBusyAction('restore');
    setStatusMsg('');
    try {
      const res = await adminOpsApi.restoreBackup(selectedProjectId, filename);
      setStatusMsg(`Restored ${res.timelines_restored} timeline(s) from ${filename}`);
    } catch (err) {
      if (isForbidden(err)) setAdminForbidden(true);
      setErrorMsg(describeAdminError(err, 'Restore failed. Please try again.'));
    } finally {
      setBusyAction('');
    }
  };

  const handleRunEval = async () => {
    setBusyAction('eval');
    setStatusMsg('');
    try {
      const res = await adminOpsApi.runEvalSuite();
      setEvalResult(res);
    } catch (err) {
      if (isForbidden(err)) setAdminForbidden(true);
      setErrorMsg(describeAdminError(err, 'Eval suite failed. Please try again.'));
    } finally {
      setBusyAction('');
    }
  };

  const handleRunBenchmark = async () => {
    setBusyAction('benchmark');
    setStatusMsg('');
    try {
      const res = await adminOpsApi.benchmark();
      setBenchResult(res);
    } catch (err) {
      if (isForbidden(err)) setAdminForbidden(true);
      setErrorMsg(describeAdminError(err, 'Benchmark failed. Please try again.'));
    } finally {
      setBusyAction('');
    }
  };

  const handleToggleOptIn = async () => {
    if (!privacy) return;
    setBusyAction('privacy');
    try {
      const updated = await privacyApi.updateSettings({
        ai_training_opt_in: !privacy.ai_training_opt_in,
      });
      setPrivacy(updated);
      setPrivacyError('');
    } catch (err) {
      setPrivacyError(errorMessage(err, 'Privacy setting save nahi hui'));
    } finally {
      setBusyAction('');
    }
  };

  const handleDownloadGdpr = async () => {
    try {
    const data = await privacyApi.exportData();
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'my_ai_video_director_data.json';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    } catch (err) {
      setPrivacyError(errorMessage(err, 'GDPR export download nahi hua'));
    }
  };

  return (
    <div className="director min-h-screen">
      <header className="director-bar">
        <Link href="/projects" className="director-btn ghost icon" aria-label="Back to projects">
          <ArrowLeft size={16} />
        </Link>
        <div className="flex-1">
          <div className="director-kicker">AI Video Director · Operations</div>
          <h1 className="mt-1 text-base font-semibold">System Monitoring, Backups &amp; Governance</h1>
        </div>
        <button className="director-btn" onClick={() => void loadAll()} disabled={loading} aria-label="Refresh admin data">
          <RefreshCw size={14} className={loading ? 'animate-spin' : ''} /> Refresh
        </button>
        <LogoutButton />
      </header>

      <main id="main-content" className="mx-auto max-w-6xl px-5 py-8 space-y-6">
        {errorMsg && <div role="alert" className="director-notice error">{errorMsg}</div>}
        {statusMsg && <div className="director-notice"><CheckCircle2 size={15} /> {statusMsg}</div>}

        <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="director-panel p-4 rounded-xl border border-[#29313b]">
            <div className="text-xs director-muted">Projects</div>
            <div className="mt-2 text-2xl font-semibold">{stats?.project_count ?? '—'}</div>
          </div>
          <div className="director-panel p-4 rounded-xl border border-[#29313b]">
            <div className="text-xs director-muted">Active Jobs</div>
            <div className="mt-2 text-2xl font-semibold">{stats?.active_jobs ?? '—'}</div>
          </div>
          <div className="director-panel p-4 rounded-xl border border-[#29313b]">
            <div className="text-xs director-muted">HTTP Requests (p95 ms)</div>
            <div className="mt-2 text-2xl font-semibold">
              {metrics?.requests_total ?? '—'}{' '}
              <span className="text-xs director-muted">({metrics?.latency_ms?.p95 ?? '—'}ms)</span>
            </div>
          </div>
          <div className="director-panel p-4 rounded-xl border border-[#29313b]">
            <div className="text-xs director-muted">Open Errors</div>
            <div className="mt-2 text-2xl font-semibold">{stats?.open_errors ?? '—'}</div>
          </div>
        </section>

        <section className="grid gap-6 lg:grid-cols-2">
          <div className="director-panel p-5 rounded-xl border border-[#29313b] space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-semibold text-sm">
                <Cpu size={16} /> Hardware Encoders &amp; Recovery
              </div>
              <button
                className="director-btn"
                onClick={() => void handleRecover()}
                disabled={adminForbidden || busyAction === 'recover'}
              >
                {busyAction === 'recover' ? <Loader2 size={14} className="animate-spin" /> : <Wrench size={14} />}
                Recover Stalled Jobs
              </button>
            </div>
            <div className="flex flex-wrap gap-2 text-xs">
              <span className="director-badge">
                FFmpeg: {caps == null ? '—' : caps.ffmpeg_available ? 'Ready' : 'Missing'}
              </span>
              {caps?.hardware_encoders &&
                Object.entries(caps.hardware_encoders).map(([enc, ok]) => {
                  const compiled = Boolean(caps?.compiled_encoders?.[enc]);
                  return (
                    <span key={enc} className={`director-badge ${ok ? 'good' : ''}`}>
                      {enc}: {ok ? 'Active GPU' : compiled ? 'Compiled (No GPU)' : 'N/A'}
                    </span>
                  );
                })}
              {caps?.fallback_encoder && (
                <span className="director-badge">Fallback: {caps.fallback_encoder}</span>
              )}
            </div>
            {metrics?.top_routes?.length > 0 && (
              <div className="space-y-1 text-xs border-t border-[#29313b] pt-3">
                <div className="director-kicker">Top API Routes</div>
                {metrics.top_routes.slice(0, 5).map((r: any) => (
                  <div key={r.route} className="flex justify-between text-neutral-300">
                    <span className="truncate mr-2">{r.route}</span>
                    <span className="director-muted">{r.count}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="director-panel p-5 rounded-xl border border-[#29313b] space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-semibold text-sm">
                <Activity size={16} /> AI Structural Benchmark Suite
              </div>
              <button
                className="director-btn primary"
                onClick={() => void handleRunEval()}
                disabled={adminForbidden || busyAction === 'eval'}
              >
                {busyAction === 'eval' ? <Loader2 size={14} className="animate-spin" /> : 'Run Eval Suite'}
              </button>
            </div>
            {evalResult ? (
              <div className="space-y-2 text-xs">
                <div>
                  Passed <strong>{evalResult.passed}/{evalResult.total}</strong> ({Math.round((evalResult.pass_rate || 0) * 100)}%)
                </div>
                {evalResult.results?.map((item: any) => (
                  <div key={item.name} className="flex justify-between bg-[#10151c] p-2 rounded">
                    <span>{item.name}</span>
                    <span className={item.passed ? 'text-emerald-400' : 'text-rose-400'}>
                      {item.passed ? 'PASS' : 'FAIL'} · Score {item.evaluation?.quality_score}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs director-muted">Run the regression suite to validate AI timeline outputs.</p>
            )}
          </div>
        </section>

        <section className="grid gap-6 lg:grid-cols-2">
          <div className="director-panel p-5 rounded-xl border border-[#29313b] space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-semibold text-sm">
                <Cpu size={16} /> Isolated Celery Worker Queues
              </div>
              <span className="text-[11px] director-muted">
                {queueInfo == null ? '—' : queueInfo.celery_enabled ? 'Celery Active' : 'Local Sync Fallback'}
              </span>
            </div>
            <div className="space-y-1.5 text-xs">
              {queueInfo?.queues &&
                Object.entries(queueInfo.queues).map(([qName, cfg]: [string, any]) => (
                  <div key={qName} className="bg-[#10151c] p-2 rounded flex justify-between gap-2">
                    <span className="font-mono text-amber-300">{qName}</span>
                    <span className="director-muted truncate">{cfg.purpose}</span>
                  </div>
                ))}
            </div>
          </div>

          <div className="director-panel p-5 rounded-xl border border-[#29313b] space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-semibold text-sm">
                <Activity size={16} /> Scalability Benchmark (Up to 250 Clips)
              </div>
              <button
                className="director-btn primary"
                onClick={() => void handleRunBenchmark()}
                disabled={adminForbidden || busyAction === 'benchmark'}
              >
                {busyAction === 'benchmark' ? <Loader2 size={14} className="animate-spin" /> : 'Run Benchmark'}
              </button>
            </div>
            {benchResult ? (
              <div className="space-y-1.5 text-xs">
                <div className={benchResult.slos_passed ? 'text-emerald-400' : 'text-rose-400'}>
                  SLOs {benchResult.slos_passed ? 'PASSED' : 'EXCEEDED'} · Visual AI {benchResult.embedding_throughput_fps} fps
                </div>
                {benchResult.tiers?.map((t: any) => (
                  <div key={t.tier} className="flex justify-between bg-[#10151c] p-2 rounded">
                    <span>{t.tier} ({t.clip_count} clips)</span>
                    <span>{t.total_ms} ms / {t.slo_budget_ms} ms</span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs director-muted">Run synthetic small/medium/250-clip compiler &amp; visual throughput checks.</p>
            )}
          </div>
        </section>

        <section className="grid gap-6 lg:grid-cols-2">
          <div className="director-panel p-5 rounded-xl border border-[#29313b] space-y-4">
            <div className="flex items-center gap-2 font-semibold text-sm">
              <FolderArchive size={16} /> Project ZIP Backup &amp; Restore
            </div>
            <div className="flex gap-2">
              <select
                aria-label="Project to back up" className="director-input flex-1"
                value={selectedProjectId}
                onChange={(e) => setSelectedProjectId(e.target.value)}
              >
                {projects.length === 0 && <option value="">Koi project nahi / access nahi</option>}
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
              <button
                className="director-btn primary"
                onClick={() => void handleBackup()}
                disabled={adminForbidden || !selectedProjectId || busyAction === 'backup'}
              >
                Backup ZIP
              </button>
            </div>
            <div className="space-y-2 max-h-40 overflow-y-auto text-xs">
              {backupsError && <div role="alert" className="text-rose-300">{backupsError}</div>}
              {!backupsError && backups.length === 0 && <div className="director-muted">No ZIP backups yet for selected project.</div>}
              {backups.map((b) => (
                <div key={b.filename} className="flex items-center justify-between bg-[#10151c] p-2 rounded">
                  <span className="truncate mr-2">{b.filename}</span>
                  <button
                    className="director-btn"
                    onClick={() => void handleRestore(b.filename)}
                    disabled={adminForbidden || busyAction === 'restore'}
                  >
                    <ArchiveRestore size={12} /> Restore
                  </button>
                </div>
              ))}
            </div>
          </div>

          <div className="director-panel p-5 rounded-xl border border-[#29313b] space-y-4">
            <div className="flex items-center gap-2 font-semibold text-sm">
              <ShieldCheck size={16} /> Privacy &amp; GDPR Controls
            </div>
            {privacyError && <p role="alert" className="text-xs text-rose-300">{privacyError}</p>}
            {!privacy && !privacyError && !loading && (
              <p className="text-xs director-muted">Privacy settings uplabdh nahi hain.</p>
            )}
            {privacy && (
              <div className="space-y-3 text-xs">
                <label className="director-check">
                  <input
                    type="checkbox"
                    checked={Boolean(privacy.ai_training_opt_in)}
                    disabled={busyAction === 'privacy'}
                    onChange={() => void handleToggleOptIn()}
                  />
                  <span>Allow opt-in dataset extraction for AI model improvements</span>
                </label>
                <div className="director-muted">Retention Window: {privacy.retention_days} days</div>
                <button className="director-btn" onClick={() => void handleDownloadGdpr()}>
                  <Download size={14} /> Export Personal GDPR Archive (JSON)
                </button>
              </div>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
