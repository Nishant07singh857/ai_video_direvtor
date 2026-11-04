'use client';

import { useEffect, useState } from 'react';
import { CreditCard, Database, Loader2, RefreshCw, Zap } from 'lucide-react';
import { billingApi } from '@/lib/api';

interface UsageData {
  storage_gb?: number;
  renders_this_month?: number;
  api_calls_this_month?: number;
  plan?: string;
  [key: string]: unknown;
}

interface Plan {
  name: string;
  price_usd?: number;
  price_label?: string;
  features?: string[];
  current?: boolean;
}

const PLAN_COLORS: Record<string, string> = {
  free: 'border-[#29313b]',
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
      const [usageRes, plansRes] = await Promise.all([
        billingApi.usage(),
        billingApi.plans(),
      ]);
      setUsage(usageRes.data ?? null);
      setPlans(plansRes.data?.plans ?? []);
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? e?.message ?? 'Failed to load billing data');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void loadData(); }, []);

  async function handleSubscribe(planName: string) {
    setSubscribing(planName);
    setError('');
    setSuccessMsg('');
    try {
      await billingApi.subscribe(planName);
      setSuccessMsg(`Successfully subscribed to ${planName} plan!`);
      await loadData();
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? 'Subscription failed');
    } finally {
      setSubscribing(null);
    }
  }

  const currentPlan = usage?.plan ?? 'free';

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

      {/* Current Plan Badge */}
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

      {/* Usage Stats */}
      {usage && (
        <div>
          <div className="director-kicker mb-3">This Month's Usage</div>
          <div className="space-y-2">
            <UsageStat
              icon={<Database size={13} />}
              label="Storage"
              value={`${(usage.storage_gb ?? 0).toFixed(2)} GB`}
              max={100}
              current={usage.storage_gb ?? 0}
            />
            <UsageStat
              icon={<Zap size={13} />}
              label="Renders"
              value={String(usage.renders_this_month ?? 0)}
              max={50}
              current={usage.renders_this_month ?? 0}
            />
            <UsageStat
              icon={<RefreshCw size={13} />}
              label="API Calls"
              value={String(usage.api_calls_this_month ?? 0)}
              max={10000}
              current={usage.api_calls_this_month ?? 0}
            />
          </div>
        </div>
      )}

      {/* Plans */}
      <div>
        <div className="director-kicker mb-3">Plans</div>
        {loading && plans.length === 0 ? (
          <div className="director-empty"><Loader2 size={20} className="animate-spin" /></div>
        ) : (
          <div className="space-y-3">
            {plans.map(plan => {
              const planKey = plan.name?.toLowerCase() ?? 'free';
              const isCurrent = planKey === currentPlan.toLowerCase();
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
                        {plan.price_label ?? (plan.price_usd === 0 ? 'Free' : plan.price_usd != null ? `\$${plan.price_usd}/mo` : '—')}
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
                        ? <><Loader2 size={12} className="animate-spin" /> Processing…</>
                        : <><CreditCard size={12} /> Upgrade to {plan.name}</>}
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
