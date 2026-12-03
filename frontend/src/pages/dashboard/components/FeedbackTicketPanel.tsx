import { RecordingButton } from '@/components/feature/RecordingControls';
import { useEffect, useRef, useState } from 'react';
import { feedbackApi, type FeedbackQualityTicket, type FeedbackQualityTicketAction, type FeedbackQualityTicketStatus } from '@/api/feedback';
import { qualityReviewTicketDetail, updateQualityReviewTicket } from '@/api/coachingQualityReviews';

const field = 'w-full rounded-lg border border-background-300 bg-background-50 px-3 py-2 text-sm text-foreground-900';
const button = 'rounded-lg border border-primary-200 px-3 py-2 text-xs font-semibold text-primary-700 disabled:opacity-50';

export default function FeedbackTicketPanel({ responseId, reviewId, onSaved, onDirtyChange, onBusyChange }: {
  responseId?: number;
  reviewId?: string;
  onSaved: (ticket: FeedbackQualityTicket) => void;
  onDirtyChange: (dirty: boolean) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const [ticket, setTicket] = useState<FeedbackQualityTicket | null>(null);
  const [assignees, setAssignees] = useState<{ id: number; name: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState('');
  const [assignee, setAssignee] = useState('');
  const [status, setStatus] = useState('');
  const alive = useRef(true);
  const inFlight = useRef(false);
  const operation = useRef<{ key: string; id: string } | null>(null);
  const allowedStatuses: FeedbackQualityTicketStatus[] = reviewId ? ['Open', 'Closed'] : ['Open', 'Pending', 'Closed'];

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    let active = true;
    setLoading(true); setError('');
    void (reviewId ? qualityReviewTicketDetail(reviewId) : feedbackApi.qualityTicketDetail(responseId!)).then(result => {
      if (!active) return;
      setTicket(result.ticket); setAssignees(result.assignees);
      setAssignee(result.ticket?.assignedAccountId == null ? '' : String(result.ticket.assignedAccountId));
      setStatus(result.ticket?.status || '');
    }).catch(reason => { if (active) setError(reason instanceof Error ? reason.message : 'Ticket could not be loaded.'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [responseId, reviewId, retry]);

  const dirty = Boolean(note.trim() || (ticket && (status !== ticket.status
    || assignee !== (ticket.assignedAccountId == null ? '' : String(ticket.assignedAccountId)))));
  useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => {
    if (dirty || saving || loading) return;
    const interval = window.setInterval(() => {
      if (document.visibilityState === 'visible') setRetry(value => value + 1);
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
      if (action.action === 'note') setNote('');
      if (action.action === 'assign') setAssignee(result.ticket.assignedAccountId == null ? '' : String(result.ticket.assignedAccountId));
      if (action.action === 'status' || action.action === 'sync') setStatus(result.ticket.status);
      operation.current = null;
      onSaved(result.ticket);
    } catch (reason) {
      if (alive.current) setError(reason instanceof Error ? reason.message : 'The ticket change could not be confirmed. Retry the same action.');
    } finally {
      inFlight.current = false;
      if (alive.current) { setSaving(false); onBusyChange(false); }
    }
  };

  return <section aria-label="Quality ticket management" className="space-y-4 rounded-xl border border-primary-200 bg-background-50 p-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h3 className="text-sm font-bold text-foreground-950">Quality ticket {ticket?.publicId || ''}</h3>
      <RecordingButton type="button" className={button} disabled={saving || loading} onClick={() => {
        if (!dirty || window.confirm('Refresh the saved status and assignment? Your internal note will be kept.')) setRetry(value => value + 1);
      }}>Refresh ticket</RecordingButton>
    </div>
    {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-xs text-red-800">{error} Your unsaved note has been kept.</p>}
    {loading ? <p role="status" className="text-xs text-foreground-600">Loading ticket…</p> : ticket ? <>
      {ticket.syncPending && <div role="alert" className="rounded-lg bg-amber-50 p-3 text-xs text-amber-900">
        {ticket.automationPending
          ? ticket.automationError || `${reviewId ? 'Your audit' : 'Your feedback'} is saved. Automatic Quality ticket creation/synchronization is pending.`
          : 'The Ticketing system accepted a status change. Its LMS update still needs confirmation.'}
        <RecordingButton type="button" className={`${button} ml-2`} disabled={saving} onClick={() => void save({ action: 'sync' })}>Retry synchronization</RecordingButton>
      </div>}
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
      <div className="border-t border-background-200 pt-4">
        <h4 className="text-xs font-bold text-foreground-900">Internal notes</h4>
        <p className="mt-1 text-xs text-foreground-500">Staff only. These notes are never sent to the learner.</p>
        <ul className="my-3 space-y-2">{ticket.notes?.map(item => <li key={item.id} className="rounded-lg bg-background-100 p-3">
          <p className="whitespace-pre-wrap break-words text-sm text-foreground-800">{item.body}</p>
          <p className="mt-2 text-[11px] text-foreground-500">{item.author} · {new Date(item.createdAt).toLocaleString('en-GB', { timeZone: 'Europe/London' })}</p>
        </li>)}</ul>
        <label htmlFor="feedback-ticket-note" className="sr-only">New internal note</label>
        <textarea id="feedback-ticket-note" value={note} maxLength={4000} rows={3} className={field} placeholder="Add an internal follow-up note…" disabled={saving || ticket.syncPending} onChange={event => setNote(event.target.value)} />
        <RecordingButton type="button" className={`${button} mt-2`} disabled={saving || ticket.syncPending || !note.trim()} onClick={() => void save({ action: 'note', body: note.trim() })}>{saving ? 'Saving…' : 'Add internal note'}</RecordingButton>
      </div>
    </> : !error && <p className="text-xs text-foreground-600">No Quality ticket is linked to this {reviewId ? 'audit' : 'response'}.</p>}
  </section>;
}
