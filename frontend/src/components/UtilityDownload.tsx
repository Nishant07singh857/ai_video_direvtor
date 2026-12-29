'use client';

import { useState } from 'react';
import { Download, Loader2 } from 'lucide-react';
import { downloadUtilityOutput, errorMessage } from '@/lib/api';

/** Utility outputs used to dead-end as a server filesystem path.
 * Now every output carries a signed download_url and this button
 * fetches it through the authenticated client. */
export function UtilityDownload({ downloadUrl, label = 'Download karo' }: {
  downloadUrl?: string | null;
  label?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!downloadUrl) {
    return (
      <p className="text-[11px] text-amber-300">
        Output bana, lekin download link nahi mila — dobara try karo.
      </p>
    );
  }
  return (
    <span className="block">
      <button
        type="button"
        disabled={busy}
        onClick={async () => {
          setBusy(true); setError(null);
          try { await downloadUtilityOutput(downloadUrl); }
          catch (e) { setError(errorMessage(e, 'Download nahi hua')); }
          finally { setBusy(false); }
        }}
        className="flex items-center gap-1.5 rounded bg-emerald-700 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
      >
        {busy ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />}
        {busy ? 'Download ho raha hai…' : label}
      </button>
      {error && <span role="alert" className="mt-1 block text-[11px] text-rose-300">{error}</span>}
    </span>
  );
}
