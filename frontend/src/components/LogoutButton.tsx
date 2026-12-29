'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, LogOut } from 'lucide-react';
import { authApi } from '@/lib/api';
import { useAuthStore } from '@/lib/store';

/** Sign-out was impossible from the UI (authApi.logout had no caller). */
export function LogoutButton({ className = 'director-btn' }: { className?: string }) {
  const router = useRouter();
  const clearAuth = useAuthStore((state) => state.clearAuth);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function logout() {
    setBusy(true); setError('');
    try {
      await authApi.logout();
      clearAuth();
      router.push('/login');
    } catch {
      setError('Sign out failed — try again.');
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" className={className} onClick={() => void logout()} disabled={busy}>
        {busy ? <Loader2 size={14} className="animate-spin" /> : <LogOut size={14} />}
        Sign out
      </button>
      {error && <span role="alert" className="text-[11px] text-rose-300">{error}</span>}
    </>
  );
}
