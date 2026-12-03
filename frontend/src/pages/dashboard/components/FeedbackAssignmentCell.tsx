import { RecordingButton } from '@/components/feature/RecordingControls';
import { useEffect, useId, useRef, useState } from 'react';
import { Pencil } from 'lucide-react';
import { feedbackApi, type FeedbackQualityTicket } from '@/api/feedback';
import { qualityReviewTicketDetail, updateQualityReviewTicket } from '@/api/coachingQualityReviews';
import styles from './FeedbacksPage.module.css';

type TicketOwner = { responseId: number; reviewId?: never } | { reviewId: string; responseId?: never };

export default function FeedbackAssignmentCell({ responseId, reviewId, ticket, available, onSaved }: TicketOwner & {
  ticket?: FeedbackQualityTicket;
  available: boolean;
  onSaved: (ticket: FeedbackQualityTicket) => void;
}) {
  const ownerLabel = reviewId ? `quality audit ${reviewId}` : `feedback response ${responseId}`;
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const select = useRef<HTMLSelectElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  const inFlight = useRef(false);
  const alive = useRef(true);
  const operation = useRef<{ accountId: number | null; requestId: string } | null>(null);
  const [editing, setEditing] = useState(false);
  const [retry, setRetry] = useState(0);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [detail, setDetail] = useState<FeedbackQualityTicket | null>(null);
  const [assignees, setAssignees] = useState<{ id: number; name: string }[]>([]);
  const [choice, setChoice] = useState<string | null>(null);

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    if (editing) wasEditing.current = true;
    else if (wasEditing.current) { trigger.current?.focus(); wasEditing.current = false; }
  }, [editing]);
  useEffect(() => {
    if (!editing) return;
    let active = true;
    setLoading(true); setDetail(null); setError('');
    void (reviewId ? qualityReviewTicketDetail(reviewId) : feedbackApi.qualityTicketDetail(responseId!)).then(result => {
      if (!active) return;
      setDetail(result.ticket); setAssignees(result.assignees);
      setChoice(current => current ?? (result.ticket?.assignedAccountId == null ? '' : String(result.ticket.assignedAccountId)));
    }).catch(reason => {
      if (active) setError(reason instanceof Error ? reason.message : 'Assignment options could not be loaded.');
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [editing, responseId, reviewId, retry]);
  useEffect(() => {
    if (editing) (loading ? cancel.current : select.current ?? cancel.current)?.focus();
  }, [editing, loading]);

  const changed = Boolean(detail && choice !== null && (choice !== (detail.assignedAccountId == null ? '' : String(detail.assignedAccountId))
    || (!choice && detail.assignedTo)));
  useEffect(() => {
    if (!editing || (!changed && !saving)) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [editing, changed, saving]);

  const save = async () => {
    if (!detail || choice === null || !changed || detail.syncPending || inFlight.current) return;
    const accountId = choice ? Number(choice) : null;
    if (!operation.current || operation.current.accountId !== accountId) operation.current = { accountId, requestId: crypto.randomUUID() };
    inFlight.current = true; setSaving(true); setError('');
    try {
      const payload = {
        action: 'assign', accountId, requestId: operation.current.requestId, expectedVersion: detail.version,
      } as const;
      const result = await (reviewId ? updateQualityReviewTicket(reviewId, payload) : feedbackApi.updateQualityTicket(responseId!, payload));
      if (!alive.current) return;
      onSaved(result.ticket);
      operation.current = null;
      setEditing(false);
    } catch (reason) {
      if (alive.current) setError(reason instanceof Error ? reason.message : 'Assignment could not be confirmed. Retry the same selection.');
    } finally {
      inFlight.current = false;
      if (alive.current) setSaving(false);
    }
  };

  if (!editing) return available ? <RecordingButton ref={trigger} type="button" className={styles.assignmentButton}
    disabled={!ticket || ticket.syncPending} aria-label={`Change assignment for ${ownerLabel}`}
    aria-expanded={false} title={!ticket ? `No Quality ticket is linked to this ${reviewId ? 'audit' : 'response'}.` : ticket.syncPending ? 'Finish ticket synchronization before assigning staff.' : 'Change assigned staff'}
    onClick={() => { setChoice(null); setError(''); operation.current = null; setEditing(true); }}>
    <span>{ticket ? ticket.assignedTo || 'Unassigned' : reviewId ? 'No ticket' : 'Unassigned'}</span><Pencil size={12} aria-hidden="true" />
  </RecordingButton> : <span>—</span>;

  const unavailable = Boolean(choice && !assignees.some(item => String(item.id) === choice));
  return <form className={styles.assignmentEditor} aria-label={`Assign ${ownerLabel}`} aria-busy={loading || saving}
    onSubmit={event => { event.preventDefault(); void save(); }} onKeyDown={event => {
      if (event.key === 'Escape' && !inFlight.current) { event.preventDefault(); event.stopPropagation(); setEditing(false); }
    }}>
    {loading && <p role="status">Loading staff…</p>}
    {error && <p role="alert">{error}</p>}
    {!loading && detail && <>
      <label htmlFor={id}>Assigned staff member</label>
      <select ref={select} id={id} value={choice ?? ''} disabled={saving || detail.syncPending} onChange={event => setChoice(event.target.value)}>
        <option value="">Unassigned</option>
        {unavailable && <option value={choice!} disabled>{detail.assignedTo || 'Selected staff member'} (unavailable)</option>}
        {assignees.map(person => <option key={person.id} value={person.id}>{person.name}</option>)}
      </select>
      {detail.assignedAccountId == null && detail.assignedTo && <p>Currently assigned to {detail.assignedTo}</p>}
      {detail.syncPending && <p>Finish ticket synchronization before assigning staff.</p>}
    </>}
    {!loading && !detail && !error && <p>No Quality ticket is linked to this {reviewId ? 'audit' : 'response'}.</p>}
    <div className={styles.assignmentActions}>
      <RecordingButton type="submit" className={styles.button} disabled={loading || saving || !detail || detail.syncPending || !changed || unavailable}>{saving ? 'Saving…' : 'Save assignment'}</RecordingButton>
      <RecordingButton ref={cancel} type="button" className={styles.button} disabled={saving} onClick={() => setEditing(false)}>Cancel</RecordingButton>
      {error && <RecordingButton type="button" className={styles.button} disabled={loading || saving} onClick={() => setRetry(value => value + 1)}>Refresh options</RecordingButton>}
    </div>
  </form>;
}
