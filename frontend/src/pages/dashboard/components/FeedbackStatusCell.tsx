import { RecordingButton } from '@/components/feature/RecordingControls';
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { ChevronDown, X } from 'lucide-react';
import { feedbackApi, type FeedbackQualityTicket, type FeedbackQualityTicketStatus } from '@/api/feedback';
import { useFloatingPanel } from '@/components/ui/floatingPanel';
import styles from './FeedbacksPage.module.css';

const statuses: FeedbackQualityTicketStatus[] = ['Open', 'Pending', 'Closed'];

export default function FeedbackStatusCell({ responseId, ticket, ticketLink, onSaved }: {
  responseId: number;
  ticket: FeedbackQualityTicket;
  ticketLink?: ReactNode;
  onSaved: (ticket: FeedbackQualityTicket) => void;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [retry, setRetry] = useState(0);
  const [detail, setDetail] = useState<FeedbackQualityTicket | null>(null);
  const [error, setError] = useState('');
  const inFlight = useRef(false);
  const alive = useRef(true);
  const operation = useRef<{ status: FeedbackQualityTicketStatus; requestId: string } | null>(null);
  const dismiss = useCallback(() => { if (!inFlight.current) setOpen(false); }, []);
  const { triggerRef, panelRef, style } = useFloatingPanel<HTMLButtonElement, HTMLDivElement>({ open, onDismiss: dismiss, align: 'start' });
  const close = () => { dismiss(); triggerRef.current?.focus(); };

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true); setDetail(null); setError('');
    void feedbackApi.qualityTicketDetail(responseId).then(result => {
      if (!active) return;
      if (result.ticket && result.ticket.id !== ticket.id) throw new Error('The linked ticket changed. Refresh the feedback list.');
      setDetail(result.ticket);
    }).catch(reason => {
      if (active) setError(reason instanceof Error ? reason.message : 'Ticket status could not be loaded.');
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [open, responseId, ticket.id, retry]);
  useEffect(() => {
    if (open) panelRef.current?.focus();
  }, [open, panelRef]);

  const save = async (status: FeedbackQualityTicketStatus) => {
    if (!detail || detail.syncPending || detail.unavailable || detail.status === status || inFlight.current) return;
    if (!operation.current || operation.current.status !== status) operation.current = { status, requestId: crypto.randomUUID() };
    inFlight.current = true; setSaving(true); setError('');
    try {
      const result = await feedbackApi.updateQualityTicket(responseId, {
        action: 'status', status, requestId: operation.current.requestId, expectedVersion: detail.version,
      });
      if (!alive.current) return;
      setDetail(result.ticket);
      onSaved(result.ticket);
      operation.current = null;
      setOpen(false);
      triggerRef.current?.focus();
    } catch (reason) {
      if (alive.current) setError(reason instanceof Error ? reason.message : 'The status change could not be confirmed. Retry or refresh the ticket.');
    } finally {
      inFlight.current = false;
      if (alive.current) setSaving(false);
    }
  };

  return <>
    <RecordingButton ref={triggerRef} type="button" className={styles.statusTrigger} data-status={ticket.status.toLowerCase()}
      disabled={ticket.syncPending || ticket.unavailable} aria-label={`Change ticket status for feedback response ${responseId}`}
      aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? id : undefined}
      onClick={() => { if (open) close(); else { operation.current = null; setOpen(true); } }}>
      <span className={styles.statusDot} aria-hidden="true" />{ticket.status}<ChevronDown size={12} aria-hidden="true" />
    </RecordingButton>
    <small>{ticketLink ?? ticket.publicId}{ticket.syncPending ? ' · Sync pending' : ''}</small>
    {open && createPortal(<div id={id} ref={panelRef} role="dialog" tabIndex={-1}
      aria-label={`Update ticket status for feedback response ${responseId}`} aria-busy={loading || saving}
      className={styles.statusPopover} style={style} onKeyDown={event => {
        if (event.key === 'Escape' && !inFlight.current) { event.preventDefault(); event.stopPropagation(); close(); }
      }}>
      <div className={styles.statusHeading}><strong>Update status · {detail?.publicId || ticket.publicId}</strong>
        <RecordingButton variant="icon" type="button" disabled={saving} aria-label="Close status options" onClick={close}><X size={15} aria-hidden="true" /></RecordingButton>
      </div>
      {loading && <p role="status">Loading ticket status…</p>}
      {error && <p role="alert">{error}</p>}
      {!loading && detail && <div className={styles.statusChoices}>{statuses.map(status => <RecordingButton key={status} type="button"
        aria-pressed={detail.status === status} disabled={saving || detail.syncPending || detail.unavailable}
        onClick={() => void save(status)}>{status}</RecordingButton>)}</div>}
      {!loading && !detail && !error && <p>No Quality ticket is linked to this response.</p>}
      {detail?.syncPending && <p>Finish ticket synchronization before changing its status.</p>}
      {detail?.unavailable && <p>{detail.error || 'The Ticketing system copy is unavailable.'}</p>}
      {saving && <p role="status">Saving status…</p>}
      {error && <RecordingButton type="button" className={styles.button} disabled={saving || loading} onClick={() => setRetry(value => value + 1)}>Refresh ticket</RecordingButton>}
    </div>, document.body)}
  </>;
}
