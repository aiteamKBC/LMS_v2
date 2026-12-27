import { useEffect, useState } from 'react';
import { feedbackApi, type FeedbackQrPublication } from '@/api/feedback';

const action = 'font-semibold text-primary-700 underline disabled:opacity-50';

export function FeedbackQrPublicationSettings({ formId, published }: { formId: number; published: boolean }) {
  const [current, setCurrent] = useState<FeedbackQrPublication | null | undefined>(undefined);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    feedbackApi.qrPublication(formId).then(({ publication }) => { if (active) setCurrent(publication); })
      .catch(error => { if (active) setError(error instanceof Error ? error.message : 'Could not load QR settings.'); });
    return () => { active = false; };
  }, [formId, attempt]);

  async function change(enabled: boolean) {
    setBusy(true);
    setError('');
    try {
      const { publication } = await feedbackApi.setQrPublication(formId, enabled);
      setCurrent(publication);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save QR settings.');
    } finally {
      setBusy(false);
    }
  }

  const selected = current?.formId === formId;
  return <div className="mt-4 space-y-2 text-xs text-foreground-700">
    {error && <p role="alert" className="text-red-700">{error}</p>}
    {current === undefined ? error
      ? <button type="button" onClick={() => { setError(''); setAttempt(attempt + 1); }} className={action}>Try again</button>
      : <p role="status">Loading QR settings…</p>
      : <>
        <p>{current ? <>QR form: <strong>{current.title}</strong> · {current.available ? 'Open' : 'Unavailable'}</> : 'No form selected for this QR yet.'}</p>
        {!published && <p>Publish this form before selecting it for the QR.</p>}
        <div className="flex flex-wrap gap-4">
          <button type="button" disabled={busy || !published} className={action} onClick={() => void change(true)}>
            {selected ? 'Update QR form' : 'Use this form for the QR'}
          </button>
          {selected && <button type="button" disabled={busy} className={action} onClick={() => void change(false)}>Remove from QR</button>}
        </div>
      </>}
  </div>;
}
