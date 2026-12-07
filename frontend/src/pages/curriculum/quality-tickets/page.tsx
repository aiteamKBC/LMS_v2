import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { allQualityReviewTickets, qualityTicketBucket, type QualityReviewTicket, type QualityReviewTicketListItem, type QualityTicketBucket } from '@/api/coachingQualityReviews';
import type { FeedbackQualityTicket } from '@/api/feedback';
import { BUSINESS_TIME_ZONE } from '@/lib/timeZones';
import { loadQualityAuditRecordsForTickets } from '@/pages/executive/qualityData';
import type { QualityRecord } from '@/types/qms';
import { useUnsavedReviewGuard } from '@/pages/coach/shared/useUnsavedReviewGuard';
import FeedbackTicketPanel from '@/pages/dashboard/components/FeedbackTicketPanel';
import QualityModal from '@/pages/coaching-recordings/QualityModal';
import TicketDashboard, { type TicketFilter } from './TicketDashboard';
import { qualityTicketsPath } from './links';

const dateLabel = (value: string | null) => value && !Number.isNaN(Date.parse(value))
  ? new Intl.DateTimeFormat('en-GB', { timeZone: BUSINESS_TIME_ZONE, day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(value))
  : 'Not recorded';
const statusStyle = (bucket: QualityTicketBucket) => bucket === 'open'
  ? 'bg-emerald-100 text-emerald-900'
  : bucket === 'closed' ? 'bg-slate-100 text-slate-800'
    : 'bg-amber-100 text-amber-900';

function TicketDetail({ item, onSaved }: { item: QualityReviewTicketListItem; onSaved: (ticket: FeedbackQualityTicket) => void }) {
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const leave = useUnsavedReviewGuard(dirty || busy);

  return <section aria-label="Selected Quality ticket" className="space-y-4 p-4 sm:p-6">
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {([
        ['Review form', item.formTitle], ['Coach', item.coachName],
        ['Learner', item.learnerName], ['Meeting', dateLabel(item.meetingStartsAt)],
      ] as const).map(([label, value]) => <div key={label} className="rounded-xl bg-primary-50 p-4">
        <p className="text-xs font-semibold uppercase tracking-wide text-primary-700">{label}</p>
        <p className="mt-2 text-sm font-semibold text-primary-950">{value || 'Not recorded'}</p>
      </div>)}
    </div>
    {item.ticket.concernCleared && <p role="note" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">This review currently has no Red or Amber rating. Its existing ticket remains available for follow-up and manual closure.</p>}
    <div className="rounded-2xl bg-white p-1 sm:p-2">
      <FeedbackTicketPanel reviewId={item.reviewId} notesFirst onSaved={onSaved} onDirtyChange={setDirty} onBusyChange={setBusy} />
    </div>
    {leave.leavePending && <QualityModal title="Unsaved ticket changes" onClose={leave.cancelLeave}>
      <p className="text-sm text-foreground-700">Your unsaved ticket changes will be lost if you leave this page.</p>
      <div className="mt-4 flex justify-end gap-3">
        <button type="button" className="rounded-lg border border-background-300 px-4 py-2 text-sm font-semibold" onClick={leave.cancelLeave}>Stay</button>
        <button type="button" className="rounded-lg bg-red-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50" disabled={busy} onClick={leave.confirmLeave}>Discard and leave</button>
      </div>
    </QualityModal>}
  </section>;
}

export default function QualityTicketsPage() {
  const [params] = useSearchParams();
  const selectedId = params.get('review') || '';
  const formType = params.get('form') || '';
  const [tickets, setTickets] = useState<QualityReviewTicketListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [withoutTickets, setWithoutTickets] = useState<QualityRecord[]>([]);
  const [withoutLoading, setWithoutLoading] = useState(true);
  const [withoutError, setWithoutError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<TicketFilter>(formType ? 'reviews' : 'all');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    void allQualityReviewTickets(controller.signal).then((items) => {
      if (!controller.signal.aborted) setTickets(items);
    }).catch((reason) => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Quality tickets could not be loaded.');
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [refresh]);

  useEffect(() => {
    const controller = new AbortController();
    setWithoutLoading(true); setWithoutError('');
    void loadQualityAuditRecordsForTickets(controller.signal).then(records => {
      if (!controller.signal.aborted) setWithoutTickets(records.filter(record => record.reviewStatus === 'completed'));
    }).catch(reason => {
      if (!controller.signal.aborted) setWithoutError(reason instanceof Error ? reason.message : 'Reviews without tickets could not be loaded.');
    }).finally(() => { if (!controller.signal.aborted) setWithoutLoading(false); });
    return () => controller.abort();
  }, [refresh]);

  const selected = tickets.find((item) => item.reviewId === selectedId);
  const onTicketSaved = (saved: FeedbackQualityTicket) => setTickets((current) => current.map((item) =>
    item.reviewId === selectedId ? { ...item, ticket: { ...item.ticket, ...saved } as QualityReviewTicket } : item));

  return <section aria-label="Quality Tickets" className="mx-auto w-full max-w-[1600px] space-y-5">
      <header className="flex flex-wrap items-center gap-4 rounded-2xl border border-primary-100 bg-white p-5 shadow-sm">
        <span className="flex size-14 shrink-0 items-center justify-center rounded-xl bg-primary-50 text-2xl text-primary-700" aria-hidden="true">
          <i className="ri-ticket-2-line" />
        </span>
        <div className="min-w-0 flex-1">
          <h1 className="font-heading text-2xl font-bold text-primary-950">{selected ? selected.ticket.publicId || 'Quality ticket' : 'Quality Tickets'}</h1>
          <p className="mt-1 text-sm text-primary-600">{selected
            ? selected.formTitle + ' · ' + selected.coachName + ' · ' + selected.learnerName
            : formType ? `Showing Quality tickets and reviews for ${formType}.`
              : 'Start with "What needs you now". Click any card to see the matching tickets or reviews.'}</p>
          {!selectedId && <p className="mt-1 text-xs text-primary-600">A ticket stays Open until the Quality Team closes it, even if its review no longer has Red or Amber.</p>}
        </div>
        {selected && <span className={`rounded-full px-3 py-1.5 text-xs font-semibold ${statusStyle(qualityTicketBucket(selected.ticket))}`}>{selected.ticket.status}</span>}
        {selectedId && <div className="flex flex-wrap items-center gap-3 text-sm font-semibold">
          <Link to={qualityTicketsPath} className="rounded-xl border border-primary-200 px-3 py-2 text-primary-800 hover:bg-primary-50">All tickets</Link>
          {selected && <Link to={'/curriculum/coaching-recordings/reviews?review=' + encodeURIComponent(selected.reviewId)}
            className="text-primary-700 hover:underline">View review</Link>}
        </div>}
      </header>
      {!selectedId && formType && <div className="flex items-center justify-between gap-3 rounded-xl border border-primary-200 bg-primary-50 px-4 py-3 text-sm text-primary-900">
        <span>Quality form: <strong>{formType}</strong></span>
        <Link to={qualityTicketsPath} className="font-semibold underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">Show all forms</Link>
      </div>}
      {selectedId ? <section className="rounded-2xl border border-primary-100 bg-[#f8f6fc] shadow-sm">
        {loading && <p role="status" className="p-6 text-sm text-primary-800">Loading Quality ticket…</p>}
        {error && <div className="p-5"><p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{error}</p>
          <button type="button" onClick={() => setRefresh(value => value + 1)} className="mt-3 rounded-lg border border-primary-200 bg-white px-4 py-2 text-sm font-semibold text-primary-800">Retry</button></div>}
        {!loading && !error && (selected
          ? <TicketDetail key={selected.reviewId} item={selected} onSaved={onTicketSaved} />
          : <p className="p-6 text-sm text-primary-800">That Quality ticket is not available.</p>)}
      </section> : <TicketDashboard tickets={tickets} ticketLoading={loading} ticketError={error} formType={formType}
        withoutTickets={withoutTickets} withoutLoading={withoutLoading} withoutError={withoutError}
        filter={filter} onFilter={setFilter} search={search} onSearch={setSearch}
        onRefresh={() => setRefresh(value => value + 1)} />}
  </section>;
}
