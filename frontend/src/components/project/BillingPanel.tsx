'use client';

import { useEffect, useState } from 'react';
import { Clock, CreditCard, Database, Loader2, RefreshCw, Zap } from 'lucide-react';
import { billingApi, errorMessage } from '@/lib/api';

interface UsageData {
  plan?: string;
  storage_gb?: number;
  renders_this_month?: number;
  render_minutes_used?: number;
  usage?: {
    renders_completed?: number;
    render_minutes_used?: number;
    storage_used_gb?: number;
  };
  limits?: {
    render_minutes?: number | null;
    storage_gb?: number | null;
  };
}

interface Plan {
  name: string;
  price_usd?: number;
  price_label?: string;
  features?: string[];
  current?: boolean;
}

const PLAN_COLORS: Record<string, string> = {
  'self-hosted': 'border-[#29313b]',
  pro: 'border-blue-500',
  enterprise: 'border-amber-400',
};

export function BillingPanel({ projectId }: { projectId?: string }) {
  const [usage, setUsage] = useState<UsageData | null>(null);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [loading, setLoading] = useState(true);
  const [subscribing, setSubscribing] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [successMsg, setSuccessMsg] = useState('');

  async function loadData() {
    setLoading(true);
    setError('');
    try {
      const [usageData, plansData] = await Promise.all([
        billingApi.usage(),
        billingApi.plans(),
      ]);
      setUsage(usageData ?? null);
      setPlans(plansData?.plans ?? []);
    } catch (e: any) {
      setError(errorMessage(e, 'Billing data load nahi hua'));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void loadData(); }, []);

  async function handleSubscribe(planName: string) {
    if (!window.confirm(`Plan "${planName}" par switch karein?`)) return;
    setSubscribing(planName);
    setError('');
    setSuccessMsg('');
    try {
      const res: any = await billingApi.subscribe(planName);
      await loadData();
      // Success only when the reloaded usage confirms the new plan.
      setSuccessMsg(
        res?.plan === planName || res?.status === 'ok'
          ? `Switched to ${planName} plan!`
          : 'Request bhej di — current plan upar verify karo.',
      );
    } catch (e: any) {
      setError(errorMessage(e, 'Plan switch nahi hua'));
    } finally {
      setSubscribing(null);
    }
  }

  const currentPlan = usage?.plan ?? 'self-hosted';
  const storageGb = usage?.usage?.storage_used_gb ?? usage?.storage_gb ?? 0;
  const rendersCompleted = usage?.usage?.renders_completed ?? usage?.renders_this_month ?? 0;
  const renderMinutes = usage?.usage?.render_minutes_used ?? usage?.render_minutes_used ?? 0;

  return (
    <div className="space-y-5 text-sm">
      <div className="flex items-center justify-between">
        <div className="director-kicker">Billing & Usage</div>
        <button className="director-btn icon" onClick={() => void loadData()} disabled={loading} title="Refresh">
          {loading ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />}
        </button>
      </div>

      {error && <p className="text-[11px] text-rose-400">{error}</p>}
      {successMsg && <p className="text-[11px] text-emerald-400">{successMsg}</p>}

      {usage && (
        <div className="rounded-md bg-[#10151c] p-3">
          <div className="flex items-center gap-2">
            <CreditCard size={14} className="text-blue-400" />
            <span className="text-[11px] director-muted">Current Plan</span>
            <span className="ml-auto rounded-full bg-blue-900/40 px-2 py-0.5 text-[11px] font-semibold text-blue-300 capitalize">
              {currentPlan}
            </span>
          </div>
        </div>
      )}

      {usage && (
        <div>
          <div className="director-kicker mb-3">Usage Summary</div>
          <div className="space-y-2">
            <UsageStat
              icon={<Database size={13} />}
              label="Storage"
              value={`${storageGb.toFixed(3)} GB`}
              max={usage.limits?.storage_gb ?? 100}
              current={storageGb}
            />
            <UsageStat
              icon={<Zap size={13} />}
              label="Completed Renders"
              value={String(rendersCompleted)}
              max={50}
              current={rendersCompleted}
            />
            <UsageStat
              icon={<Clock size={13} />}
              label="Render Minutes"
              value={`${renderMinutes.toFixed(2)} min`}
              max={usage.limits?.render_minutes ?? 600}
              current={renderMinutes}
            />
          </div>
        </div>
      )}

      <div>
        <div className="director-kicker mb-3">Plans</div>
        {loading && plans.length === 0 ? (
          <div className="director-empty"><Loader2 size={20} className="animate-spin" /></div>
        ) : (
          <div className="space-y-3">
            {plans.map(plan => {
              const planKey = plan.name?.toLowerCase() ?? 'self-hosted';
              const isCurrent = plan.current ?? (planKey === currentPlan.toLowerCase());
              return (
                <div
                  key={plan.name}
                  className={`rounded-md border p-3 space-y-2 ${PLAN_COLORS[planKey] ?? 'border-[#29313b]'} ${isCurrent ? 'bg-[#131b25]' : 'bg-[#0f1419]'}`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold capitalize text-[13px]">{plan.name}</span>
                    <div className="flex items-center gap-2">
                      {isCurrent && (
                        <span className="rounded-full bg-emerald-900/40 px-2 py-0.5 text-[10px] text-emerald-300">
                          Current
                        </span>
                      )}
                      <span className="text-[12px] director-muted">
                        {plan.price_label ?? (plan.price_usd === 0 ? 'Free' : plan.price_usd != null ? `$${plan.price_usd}/mo` : '—')}
                      </span>
                    </div>
                  </div>

                  {plan.features && plan.features.length > 0 && (
                    <ul className="space-y-1">
                      {plan.features.map((feat, i) => (
                        <li key={i} className="flex gap-2 text-[11px] director-muted">
                          <span className="text-emerald-400 shrink-0">✓</span>
                          <span>{feat}</span>
                        </li>
                      ))}
                    </ul>
                  )}

                  {!isCurrent && (
                    <button
                      className="director-btn primary w-full text-[11px] mt-1"
                      onClick={() => void handleSubscribe(plan.name)}
                      disabled={subscribing === plan.name}
                    >
                      {subscribing === plan.name
                        ? <><Loader2 size={12} className="animate-spin" /> Updating…</>
                        : <><CreditCard size={12} /> Select {plan.name}</>}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

function UsageStat({
  icon, label, value, current, max,
}: {
  icon: React.ReactNode;
  label: string;
  value: string;
  current: number;
  max: number;
}) {
  const pct = Math.min(100, max > 0 ? (current / max) * 100 : 0);
  const barColor = pct > 80 ? 'bg-rose-500' : pct > 50 ? 'bg-amber-400' : 'bg-blue-500';
  return (
    <div className="rounded bg-[#10151c] p-2.5 space-y-1.5">
      <div className="flex items-center gap-2">
        <span className="text-blue-400">{icon}</span>
        <span className="text-[11px] director-muted flex-1">{label}</span>
        <span className="text-[11px] font-mono">{value}</span>
      </div>
      <div className="h-1 w-full rounded-full bg-[#1e2a35]">
        <div className={`h-1 rounded-full transition-all ${barColor}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}
