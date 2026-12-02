import { useState } from 'react';
import { syncCountryCalendars } from '@/lib/curriculumApi';

export function CountryCalendarPanel({ onSynced }: { onSynced: () => void }) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState('');
  return <section aria-label="England holiday calendar" className="space-y-3 rounded-xl border border-background-200 bg-white p-4">
    <div className="flex items-center justify-between gap-3">
      <h2 className="text-sm font-semibold">England holiday calendar</h2>
      <button type="button" className="rounded-lg bg-primary-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50" disabled={loading} onClick={async () => {
        setLoading(true); setError(''); setResult('');
        try {
          const response = await syncCountryCalendars();
          if (response.success) {
            setResult('Official England holidays updated from GOV.UK.');
          } else {
            setError('England holidays could not be updated. Review the GOV.UK update log and retry.');
          }
          onSynced();
        } catch (reason) {
          setError(reason instanceof Error ? reason.message : 'Sync failed; retry the update.');
        } finally { setLoading(false); }
      }}>{loading ? 'Syncing...' : 'Sync England holidays'}</button>
    </div>
    <p className="text-xs text-foreground-600">Public holidays use only the England and Wales division of the official GOV.UK feed. Other countries are not imported or refreshed.</p>
    {error && <div role="alert" className="text-xs text-red-700">{error}</div>}
    {result && <p role="status" className="text-xs">{result}</p>}
    <p className="text-[11px] text-foreground-500">Future dates can change. Existing Teams meetings are updated separately.</p>
  </section>;
}
