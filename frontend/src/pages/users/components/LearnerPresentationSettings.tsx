import { useEffect, useId, useState } from 'react';
import { learnerPresentationSettings, type LearnerPresentationSettings as Settings } from '@/api/learnerPresentation';
import { useAuth } from '@/hooks/useAuth';

export function LearnerPresentationSettings({ learnerId }: { learnerId: string }) {
  const { auth } = useAuth();
  return auth.account?.role === 'admin' ? <PresentationSettings key={learnerId} learnerId={learnerId} /> : null;
}

function PresentationSettings({ learnerId }: { learnerId: string }) {
  const labelId = useId();
  const [settings, setSettings] = useState<Settings>();
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    void learnerPresentationSettings(learnerId, undefined, controller.signal).then(result => {
      if (!controller.signal.aborted) setSettings(result);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load learning settings.');
    });
    return () => controller.abort();
  }, [learnerId, attempt]);
  const save = async (enabled: boolean) => {
    if (!settings || busy) return;
    setBusy(true); setError(''); setSaved(false);
    try {
      setSettings(await learnerPresentationSettings(learnerId, { enabled, csrfToken: settings.csrfToken }));
      setSaved(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save learning settings.');
    } finally { setBusy(false); }
  };
  return <section aria-label="Learning visibility" className="space-y-3 rounded-xl border border-primary-200 bg-primary-50/40 p-4">
    <label className="flex items-start gap-3 text-sm font-semibold text-foreground-800">
      <input type="checkbox" className="mt-1 h-4 w-4 accent-primary-600" checked={settings?.showRequiredActivitiesOnly ?? false}
        disabled={!settings || busy} aria-describedby={labelId} onChange={event => void save(event.target.checked)} />
      <span>Show Required Activities Only</span>
    </label>
    <p id={labelId} className="text-sm text-foreground-600">When enabled, this learner will only see required activities in Weekly Learning and My Learning.</p>
    <p role="status" className="text-xs text-foreground-500">{busy ? 'Saving learning visibility…' : saved ? 'Learning visibility saved.' : settings ? 'Changes save automatically.' : !error ? 'Loading learning settings…' : ''}</p>
    {error && <div role="alert" className="text-sm text-red-700">{error}{!settings && <button type="button" className="ml-2 min-h-11 underline" onClick={() => setAttempt(value => value + 1)}>Retry</button>}</div>}
  </section>;
}
