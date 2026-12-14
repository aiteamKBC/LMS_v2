import { RecordingButton } from '@/components/feature/RecordingControls';
import { useEffect, useRef, useState } from 'react';
import { feedbackApi, type FeedbackQualityTicket, type FeedbackQualityTicketAction, type FeedbackQualityTicketStatus } from '@/api/feedback';
import { qualityEvidenceFileUrl, qualityReviewTicketDetail, updateQualityReviewTicket, uploadQualityReviewTicketFile } from '@/api/coachingQualityReviews';

const field = 'w-full rounded-lg border border-background-300 bg-background-50 px-3 py-2 text-sm text-foreground-900';
// A dropped connection (server restarting, network blip) is retried quietly.
const LOAD_RETRY_DELAYS_MS = [2000, 5000, 10000];
const CONNECTION_LOST = 'The connection to the LMS was interrupted.';
const isConnectionError = (reason: unknown) => reason instanceof TypeError
  || (typeof reason === 'object' && reason !== null && (reason as { status?: number }).status === 503);
const messageOf = (reason: unknown, fallback: string) =>
  reason instanceof TypeError ? CONNECTION_LOST : reason instanceof Error && reason.message ? reason.message : fallback;
const button = 'rounded-lg border border-primary-200 px-3 py-2 text-xs font-semibold text-primary-700 disabled:opacity-50';

export default function FeedbackTicketPanel({ responseId, reviewId, notesFirst = false, onSaved, onDirtyChange, onBusyChange }: {
  responseId?: number;
  reviewId?: string;
  /** Show the internal-note box above status and assignment (Quality tickets page). */
  notesFirst?: boolean;
  onSaved: (ticket: FeedbackQualityTicket) => void;
  onDirtyChange: (dirty: boolean) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const [ticket, setTicket] = useState<FeedbackQualityTicket | null>(null);
  const [assignees, setAssignees] = useState<{ id: number; name: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [loadError, setLoadError] = useState('');
  const [retry, setRetry] = useState(0);
  const loadAttempt = useRef(0);
  const hasTicket = useRef(false);
  const background = useRef(false);
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState('');
  const [assignee, setAssignee] = useState('');
  const [status, setStatus] = useState('');
  // Quality tickets: only the assignee or an admin may add notes and attachments (the server decides).
  const [canWrite, setCanWrite] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState('');
  const alive = useRef(true);
  const inFlight = useRef(false);
  const operation = useRef<{ key: string; id: string } | null>(null);
  const allowedStatuses: FeedbackQualityTicketStatus[] = reviewId ? ['Open', 'Closed'] : ['Open', 'Pending', 'Closed'];

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  // Another review or response: never show the previous ticket or reuse its retry count.
  useEffect(() => { hasTicket.current = false; loadAttempt.current = 0; setTicket(null); }, [responseId, reviewId]);
  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    // Background refreshes keep the loaded ticket on screen instead of flashing "Loading".
    const quiet = background.current && hasTicket.current;
    background.current = false;
    if (!quiet) setLoading(true);
    void (reviewId ? qualityReviewTicketDetail(reviewId) : feedbackApi.qualityTicketDetail(responseId!)).then(result => {
      if (!active) return;
      hasTicket.current = Boolean(result.ticket);
      setTicket(result.ticket); setAssignees(result.assignees);
      setAssignee(result.ticket?.assignedAccountId == null ? '' : String(result.ticket.assignedAccountId));
      setStatus(result.ticket?.status || '');
      setCanWrite(!('canWrite' in result) || result.canWrite !== false);
      setLoadError(''); loadAttempt.current = 0;
    }).catch(reason => {
      if (!active) return;
      const delay = LOAD_RETRY_DELAYS_MS[loadAttempt.current];
      if (isConnectionError(reason) && delay !== undefined) {
        setLoadError(`${messageOf(reason, 'The ticket could not be loaded.')} Retrying automatically…`);
        timer = window.setTimeout(() => {
          loadAttempt.current += 1; background.current = true; setRetry(value => value + 1);
        }, delay);
        return;
      }
      setLoadError(`${messageOf(reason, 'The ticket could not be loaded.')} Use Refresh ticket to try again.`);
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; window.clearTimeout(timer); };
  }, [responseId, reviewId, retry]);

  const dirty = Boolean(note.trim() || (ticket && (status !== ticket.status
    || assignee !== (ticket.assignedAccountId == null ? '' : String(ticket.assignedAccountId)))));
  useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => {
    if (dirty || saving || loading) return;
    const interval = window.setInterval(() => {
      if (document.visibilityState === 'visible') { background.current = true; setRetry(value => value + 1); }
    }, 30000);
    return () => window.clearInterval(interval);
  }, [dirty, saving, loading]);

  const save = async (action: FeedbackQualityTicketAction) => {
    if (!ticket || inFlight.current) return;
    const key = JSON.stringify(action);
    if (operation.current?.key !== key) operation.current = { key, id: crypto.randomUUID() };
    inFlight.current = true; setSaving(true); onBusyChange(true); setError('');
    try {
      const result = await (reviewId ? updateQualityReviewTicket(reviewId, {
        ...action, requestId: operation.current.id, expectedVersion: ticket.version,
      }) : feedbackApi.updateQualityTicket(responseId!, {
        ...action, requestId: operation.current.id, expectedVersion: ticket.version,
      }));
      if (!alive.current) return;
      setTicket(result.ticket);
      if ('canWrite' in result) setCanWrite(result.canWrite !== false);
      if (action.action === 'note') setNote('');
      if (action.action === 'assign') setAssignee(result.ticket.assignedAccountId == null ? '' : String(result.ticket.assignedAccountId));
      if (action.action === 'status' || action.action === 'sync') setStatus(result.ticket.status);
      operation.current = null;
      onSaved(result.ticket);
    } catch (reason) {
      if (alive.current) setError(reason instanceof TypeError
        ? `${CONNECTION_LOST} The change may not have been saved. Retry the same action.`
        : messageOf(reason, 'The ticket change could not be confirmed. Retry the same action.'));
    } finally {
      inFlight.current = false;
      if (alive.current) { setSaving(false); onBusyChange(false); }
    }
  };

  const attach = async (file: File | undefined) => {
    if (!file || !reviewId || uploading) return;
    if (file.size > 25 * 1024 * 1024) { setUploadError('Choose a file of up to 25 MB.'); return; }
    setUploading(true); onBusyChange(true); setUploadError('');
    try {
      const result = await uploadQualityReviewTicketFile(reviewId, file);
      if (!alive.current) return;
      setTicket(result.ticket);
      onSaved(result.ticket);
    } catch (reason) {
      if (alive.current) setUploadError(reason instanceof TypeError
        ? `${CONNECTION_LOST} The file may not have been attached. Choose it again to retry.`
        : messageOf(reason, 'The file could not be attached. Please retry.'));
    } finally {
      if (alive.current) { setUploading(false); onBusyChange(false); }
    }
  };
  const writeLocked = Boolean(reviewId) && !canWrite;
  const lockedMessage = (current: FeedbackQualityTicket) => current.assignedTo
    ? `Only ${current.assignedTo} (assigned) or an admin can add notes and attachments.`
    : 'Assign this ticket first. Then the assigned staff member or an admin can add notes and attachments.';
  const attachments = (current: FeedbackQualityTicket) => reviewId ? <div className="mt-4 border-t border-background-200 pt-4">
    <h4 className="text-sm font-bold text-foreground-950">Attachments</h4>
    <p className="mt-1 text-xs text-foreground-500">Evidence files added to this ticket. Staff only. Up to 25 MB each.</p>
    {uploadError && <p role="alert" className="mt-2 rounded-lg bg-red-50 p-3 text-xs text-red-800">{uploadError}</p>}
    {current.files?.length ? <ul className="mt-3 space-y-2">{current.files.map(file => <li key={file.id} className="flex flex-wrap items-center gap-2 rounded-lg bg-background-100 p-3 text-sm">
      <i className="ri-attachment-2 text-primary-700" aria-hidden="true" />
      <a href={qualityEvidenceFileUrl(reviewId, file.id)} className="font-semibold text-primary-800 underline-offset-2 hover:underline">{file.filename}</a>
      <span className="text-[11px] text-foreground-500">{Math.max(1, Math.round(file.size / 1024))} KB · {file.author} · {new Date(file.createdAt).toLocaleString('en-GB', { timeZone: 'Europe/London' })}</span>
    </li>)}</ul> : <p className="mt-3 text-xs text-foreground-500">No attachments yet.</p>}
    {!writeLocked && <label className={`mt-3 inline-flex min-h-10 cursor-pointer items-center gap-2 rounded-lg border border-primary-300 bg-white px-4 text-sm font-semibold text-primary-900 hover:bg-primary-50 focus-within:outline focus-within:outline-2 focus-within:outline-primary-500 ${uploading || current.syncPending ? 'pointer-events-none opacity-50' : ''}`}>
      <i className="ri-upload-2-line" aria-hidden="true" />{uploading ? 'Attaching…' : 'Attach a file'}
      <input type="file" className="sr-only" aria-label="Attach a file to this ticket" disabled={uploading || current.syncPending}
        onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; void attach(file); }} />
    </label>}
  </div> : null;

  // Quality tickets put the note box first, so follow-up on an open or escalated
  // (assigned) ticket is written straight away without scrolling past the settings.
  const notesSection = (current: FeedbackQualityTicket) => <div className={notesFirst
    ? 'rounded-xl border border-primary-200 bg-white p-4' : 'border-t border-background-200 pt-4'}>
    <h4 className={notesFirst ? 'text-sm font-bold text-foreground-950' : 'text-xs font-bold text-foreground-900'}>Internal notes</h4>
    {notesFirst && <p className="mt-1 text-xs font-semibold text-primary-800">
      {current.status}{current.assignedTo ? ` · Escalated to ${current.assignedTo}` : ' · Not escalated yet (no one assigned)'}</p>}
    <p className="mt-1 text-xs text-foreground-500">Staff only. These notes are never sent to the learner.</p>
    {writeLocked && <p role="note" className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs font-semibold text-amber-900">
      <i className="ri-lock-line mr-1" aria-hidden="true" />{lockedMessage(current)}</p>}
    {notesFirst && !writeLocked && <>
      <label htmlFor="feedback-ticket-note" className="sr-only">New internal note</label>
      <textarea id="feedback-ticket-note" value={note} maxLength={4000} rows={4} className={`${field} mt-3`} placeholder="Write a note: what was done, who was contacted, what happens next…" disabled={saving || current.syncPending} onChange={event => setNote(event.target.value)} />
      <RecordingButton type="button" className="mt-2 min-h-10 rounded-lg bg-primary-700 px-4 text-sm font-semibold text-white hover:bg-primary-800 disabled:opacity-50" disabled={saving || current.syncPending || !note.trim()} onClick={() => void save({ action: 'note', body: note.trim() })}>{saving ? 'Saving…' : 'Add internal note'}</RecordingButton>
    </>}
    {notesFirst && !current.notes?.length && <p className="mt-3 text-xs text-foreground-500">No notes yet.</p>}
    <ul className="my-3 space-y-2">{(notesFirst ? [...(current.notes ?? [])].reverse() : current.notes ?? []).map(item => <li key={item.id} className="rounded-lg bg-background-100 p-3">
      <p className="whitespace-pre-wrap break-words text-sm text-foreground-800">{item.body}</p>
      <p className="mt-2 text-[11px] text-foreground-500">{item.author} · {new Date(item.createdAt).toLocaleString('en-GB', { timeZone: 'Europe/London' })}</p>
    </li>)}</ul>
    {!notesFirst && !writeLocked && <>
      <label htmlFor="feedback-ticket-note" className="sr-only">New internal note</label>
      <textarea id="feedback-ticket-note" value={note} maxLength={4000} rows={3} className={field} placeholder="Add an internal follow-up note…" disabled={saving || current.syncPending} onChange={event => setNote(event.target.value)} />
      <RecordingButton type="button" className={`${button} mt-2`} disabled={saving || current.syncPending || !note.trim()} onClick={() => void save({ action: 'note', body: note.trim() })}>{saving ? 'Saving…' : 'Add internal note'}</RecordingButton>
    </>}
    {attachments(current)}
  </div>;

  return <section aria-label="Quality ticket management" className="space-y-4 rounded-xl border border-primary-200 bg-background-50 p-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h3 className="text-sm font-bold text-foreground-950">Quality ticket {ticket?.publicId || ''}</h3>
      <RecordingButton type="button" className={button} disabled={saving || loading} onClick={() => {
        if (!dirty || window.confirm('Refresh the saved status and assignment? Your internal note will be kept.')) {
          loadAttempt.current = 0; setRetry(value => value + 1);
        }
      }}>Refresh ticket</RecordingButton>
    </div>
    {loadError && <p role="alert" className="rounded-lg bg-red-50 p-3 text-xs text-red-800">{loadError}</p>}
    {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-xs text-red-800">{error}{note.trim() ? ' Your unsaved note has been kept.' : ''}</p>}
    {loading ? <p role="status" className="text-xs text-foreground-600">Loading ticket…</p> : ticket ? <>
      {ticket.syncPending && <div role="alert" className="rounded-lg bg-amber-50 p-3 text-xs text-amber-900">
        {ticket.automationPending
          ? ticket.automationError || `${reviewId ? 'Your audit' : 'Your feedback'} is saved. Automatic Quality ticket creation/synchronization is pending.`
          : 'The Ticketing system accepted a status change. Its LMS update still needs confirmation.'}
        <RecordingButton type="button" className={`${button} ml-2`} disabled={saving} onClick={() => void save({ action: 'sync' })}>Retry synchronization</RecordingButton>
      </div>}
      {notesFirst && notesSection(ticket)}
      <fieldset disabled={saving || ticket.syncPending} className="grid gap-4 disabled:opacity-60 sm:grid-cols-2">
        <div className="space-y-2"><label htmlFor="feedback-ticket-status" className="text-xs font-semibold text-foreground-700">Ticket status</label>
          <select id="feedback-ticket-status" className={field} value={status} onChange={event => setStatus(event.target.value)}>
            {!allowedStatuses.some(value => value === ticket.status) && <option value={ticket.status}>{ticket.status}</option>}
            {allowedStatuses.map(value => <option key={value} value={value}>{value}</option>)}
          </select>
          <RecordingButton type="button" className={button} disabled={status === ticket.status} onClick={() => void save({ action: 'status', status: status as FeedbackQualityTicketStatus })}>Save status</RecordingButton>
        </div>
        <div className="space-y-2"><label htmlFor="feedback-ticket-assignee" className="text-xs font-semibold text-foreground-700">Assigned staff member</label>
          <select id="feedback-ticket-assignee" className={field} value={assignee} onChange={event => setAssignee(event.target.value)}>
            <option value="">Unassigned</option>
            {ticket.assignedAccountId != null && !assignees.some(item => item.id === ticket.assignedAccountId) && <option value={ticket.assignedAccountId}>{ticket.assignedTo} (unavailable)</option>}
            {assignees.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
          {ticket.assignedAccountId == null && ticket.assignedTo && <p className="text-xs text-foreground-600">Currently assigned to {ticket.assignedTo}</p>}
          <RecordingButton type="button" className={button} disabled={assignee === (ticket.assignedAccountId == null ? '' : String(ticket.assignedAccountId)) && !ticket.assignedTo}
            onClick={() => void save({ action: 'assign', accountId: assignee ? Number(assignee) : null })}>Save assignment</RecordingButton>
        </div>
      </fieldset>
      {!notesFirst && notesSection(ticket)}
    </> : !loadError && <p className="text-xs text-foreground-600">No Quality ticket is linked to this {reviewId ? 'audit' : 'response'}.</p>}
  </section>;
}
