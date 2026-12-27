import { useEffect, useRef, useState } from 'react';
import { AttendeeEmailEditor } from './AttendeeEmailEditor';
import { feedbackApi, type AttendeeDistribution, type AttendeePreview, type AttendeeRecipient, type FeedbackForm } from '@/api/feedback';

export function AttendeeFeedbackManager({ form, onClose, onChanged }: {
  form: FeedbackForm; onClose: () => void; onChanged: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<AttendeePreview | null>(null);
  const [recipients, setRecipients] = useState<AttendeeRecipient[]>([]);
  const [busy, setBusy] = useState(false);
  const [emailReady, setEmailReady] = useState(false);
  const [emailDirty, setEmailDirty] = useState(false);
  const [emailBusy, setEmailBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const dialog = useRef<HTMLElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const published = form.status === 'published';
  function closeDialog() {
    if (busy || emailBusy) return;
    if (!emailDirty || window.confirm('Discard your unsaved invitation email changes?')) onClose();
  }

  useEffect(() => {
    let cancelled = false;
    const previousFocus = document.activeElement as HTMLElement | null;
    close.current?.focus();
    feedbackApi.attendees(form.id).then(result => { if (!cancelled) setRecipients(result.recipients); })
      .catch(reason => { if (!cancelled) setError(reason instanceof Error ? reason.message : 'Could not load attendees.'); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; previousFocus?.focus(); };
  }, [form.id]);

  async function reload() { setRecipients((await feedbackApi.attendees(form.id)).recipients); }

  async function inspect() {
    if (!file) return;
    setBusy(true); setError(''); setNotice(''); setPreview(null);
    try { setPreview((await feedbackApi.importAttendees(form.id, file)).preview); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not preview the spreadsheet.'); }
    finally { setBusy(false); }
  }

  async function distribute(importFile: boolean) {
    if (!emailReady) return;
    if (importFile && (!file || !preview || preview.errors.length)) return;
    setBusy(true); setError(''); setNotice('');
    try {
      let result = importFile
        ? await feedbackApi.importAttendees(form.id, file!, false)
        : await feedbackApi.retryAttendeeInvitations(form.id);
      let sent = result.sent ?? 0;
      let failed = result.failed ?? 0;
      let uncertain = result.uncertain ?? 0;
      setPreview(null);
      onChanged();
      while ((result.pending ?? 0) > 0) {
        setNotice(`${sent} guest invitation(s) sent. Sending the next batch…`);
        result = await feedbackApi.retryAttendeeInvitations(form.id, true);
        sent += result.sent ?? 0;
        failed += result.failed ?? 0;
        uncertain += result.uncertain ?? 0;
        if (result.sent + result.failed + (result.uncertain ?? 0) === 0) break;
      }
      const final = result as Partial<AttendeeDistribution>;
      setNotice(`Learner forms follow the LMS start date. ${sent} guest invitation(s) sent; ${failed} failed.${uncertain ? ` ${uncertain} unconfirmed.` : ''} ${final.remaining ?? 0} invitation(s) remain.`);
      await reload();
    } catch (reason) {
      setError(`${reason instanceof Error ? reason.message : 'Distribution could not finish.'} Imported attendees and any successful invitations are retained. Reload attendees and retry pending invitations.`);
      onChanged();
      await reload().catch(() => setError(current => `${current} The attendee list could not be refreshed.`));
    } finally { setBusy(false); }
  }

  return <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
    <section ref={dialog} role="dialog" aria-modal="true" aria-labelledby="attendee-feedback-title"
      className="max-h-[90vh] w-full max-w-4xl overflow-y-auto rounded-2xl bg-white p-5 shadow-xl"
      onKeyDown={event => {
        if (event.key === 'Escape') { event.stopPropagation(); closeDialog(); }
        if (event.key === 'Tab') {
          const items = dialog.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), a[href], textarea:not(:disabled), select:not(:disabled), iframe, [tabindex="0"]:not([aria-disabled="true"])');
          if (!items?.length) { event.preventDefault(); return; }
          const first = items[0], last = items[items.length - 1];
          if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
          else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
        }
      }}>
      <header className="flex items-start justify-between gap-4 border-b pb-4">
        <div><h2 id="attendee-feedback-title" className="text-lg font-bold text-foreground-900">Online Event Feedback</h2><p className="mt-1 text-sm text-foreground-600">{form.title}</p></div>
        <button ref={close} type="button" disabled={busy || emailBusy} onClick={closeDialog} className="rounded-lg border px-3 py-2 text-xs disabled:opacity-50">Close</button>
      </header>
      <div className="mt-4 space-y-4">
        <AttendeeEmailEditor formId={form.id} disabled={busy} onReadyChange={setEmailReady} onDirtyChange={setEmailDirty} onBusyChange={setEmailBusy} />
        <p className="text-sm text-foreground-600">Upload attendees using <strong>Name</strong> and <strong>Email</strong> columns. <strong>Organization</strong> is optional. Every row is treated as an attendee. Learners receive the form in LMS; guests receive a personal email link valid for 30 days.</p>
        <p className="text-xs text-foreground-500">Imports add attendees and preserve existing responses. Reimporting an email does not resend a successful invitation or change its original learner/guest assignment. Photo upload questions are unavailable for this feedback type.</p>
        <a href="data:text/csv;charset=utf-8,Name%2CEmail%2COrganization%0AExample%20Attendee%2Cattendee%40example.com%2C%0A" download="attendee-feedback-template.csv" className="inline-block text-sm font-semibold text-primary-700 underline">Download spreadsheet template</a>
        {!published && <p role="status" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-800">Publish this form before importing or sending invitations.</p>}
        <div className="flex flex-wrap items-end gap-3">
          <label className="min-w-0 flex-1 text-sm font-semibold">Attendance spreadsheet
            <input type="file" accept=".xlsx,.csv" disabled={busy || !published} className="mt-2 block w-full text-xs" onChange={event => { setFile(event.target.files?.[0] ?? null); setPreview(null); setNotice(''); setError(''); }} />
          </label>
          <button type="button" disabled={busy || !published || !file} onClick={() => void inspect()} className="rounded-lg border px-4 py-2 text-xs font-semibold disabled:opacity-40">Preview spreadsheet</button>
        </div>
        {preview && <section aria-label="Spreadsheet preview" className="space-y-3 rounded-xl border p-4">
          <p className="text-sm font-semibold">{preview.attendeeCount} attendee(s) · {preview.learnerCount} matched learner(s) · {preview.guestCount} guest(s)</p>
          {preview.errors.length > 0 && <div role="alert" className="max-h-40 overflow-auto text-sm text-red-700">{preview.errors.map(item => <p key={item.row}>Row {item.row}: {item.error}</p>)}</div>}
          <div role="region" aria-label="Scroll attendee preview" tabIndex={0} className="max-h-52 overflow-auto"><table className="w-full text-left text-xs"><thead><tr><th className="p-2">Name</th><th className="p-2">Email</th><th className="p-2">Organization</th><th className="p-2">Delivery</th></tr></thead><tbody>{preview.attendees.map(item => <tr key={item.row} className="border-t"><td className="p-2">{item.name}</td><td className="p-2">{item.email}</td><td className="p-2">{item.organization || '—'}</td><td className="p-2">{item.learnerId ? 'LMS' : 'Email'}</td></tr>)}</tbody></table></div>
          {preview.attendeePreviewTruncated && <p className="text-xs text-foreground-500">Showing the first 100 attendees. All validated rows will be imported.</p>}
          <button type="button" disabled={busy || !emailReady || !published || preview.errors.length > 0 || !preview.attendeeCount} onClick={() => void distribute(true)} className="rounded-lg bg-primary-600 px-4 py-2 text-xs font-semibold text-white disabled:opacity-40">Import and distribute feedback</button>
        </section>}
        {busy && <p role="status" className="text-sm text-primary-700">Processing… Please keep this window open.</p>}
        {notice && <p role="status" className="rounded-lg bg-primary-50 p-3 text-sm text-primary-800">{notice}</p>}
        {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}
        <section className="border-t pt-4"><div className="flex flex-wrap items-center justify-between gap-3"><h3 className="font-semibold">Imported attendees ({recipients.length})</h3><div className="flex gap-3"><button type="button" disabled={busy} onClick={() => { setError(''); void reload().catch(reason => setError(reason instanceof Error ? reason.message : 'Could not reload attendees.')); }} className="text-xs font-semibold text-primary-700">Reload attendees</button><button type="button" disabled={busy || !emailReady || !published || !recipients.some(item => !item.learnerId && (item.inviteStatus === 'pending' || item.inviteStatus === 'failed'))} onClick={() => void distribute(false)} className="rounded-lg border px-3 py-2 text-xs font-semibold disabled:opacity-40">Send pending / retry failed</button></div></div>
          {loading ? <p className="mt-3 text-sm">Loading attendees…</p> : <div role="region" aria-label="Scroll imported attendees" tabIndex={0} className="mt-3 max-h-64 overflow-auto"><table className="w-full text-left text-xs"><thead><tr><th className="p-2">Name / email</th><th className="p-2">Organization</th><th className="p-2">Delivery</th></tr></thead><tbody>{recipients.map(item => <tr key={item.id} className="border-t"><td className="p-2"><strong className="block">{item.name}</strong>{item.email}</td><td className="p-2">{item.organization || '—'}</td><td className="p-2">{item.learnerId ? 'Assigned in LMS' : `Email: ${item.inviteStatus === 'uncertain' ? 'unconfirmed' : item.inviteStatus}`}{item.error && <p className="mt-1 text-red-700">{item.error}</p>}</td></tr>)}</tbody></table>{!recipients.length && <p className="py-5 text-center text-sm text-foreground-500">No attendees imported yet.</p>}</div>}
        </section>
      </div>
    </section>
  </div>;
}
