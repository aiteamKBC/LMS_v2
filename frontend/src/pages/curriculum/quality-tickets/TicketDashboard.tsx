import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { qualityTicketBucket, type QualityReviewTicket, type QualityReviewTicketListItem, type QualityTicketBucket } from '@/api/coachingQualityReviews';
import { BUSINESS_TIME_ZONE } from '@/lib/timeZones';
import type { QualityRecord } from '@/types/qms';
import { qualityFormTypeLabel } from './formTypes';
import { qualityReviewHref, qualityTicketHref } from './links';

/** 'reviews' lists every completed review: ticketed ones and those without a ticket. */
export type TicketFilter = 'all' | 'reviews' | QualityTicketBucket;
type Rag = 'red' | 'amber' | 'green' | 'unrated';
type RagFilter = 'all' | Rag;
type NotesFilter = 'all' | 'has' | 'missing';

const dateLabel = (value: string | null) => value && !Number.isNaN(Date.parse(value))
  ? new Intl.DateTimeFormat('en-GB', { timeZone: BUSINESS_TIME_ZONE, day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(value))
  : 'Not recorded';

function ticketRag(ticket: QualityReviewTicket): Rag {
  if (ticket.redCleared === false) return 'red';
  if (ticket.concernCleared === false) return 'amber';
  if (ticket.concernCleared === true) return 'green';
  return 'unrated';
}

function reviewRag(record: QualityRecord): Rag {
  const counts = record.ratingCounts;
  if (!counts) return 'unrated';
  if (counts.red > 0) return 'red';
  if (counts.amber > 0) return 'amber';
  // Gold is better than Green, so a Gold-only review is Green on a RAG scale.
  if (counts.green > 0 || counts.gold > 0) return 'green';
  return 'unrated';
}

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`;
const emptyRag = (): Record<Rag, number> => ({ red: 0, amber: 0, green: 0, unrated: 0 });
const PAGE_SIZE = 20;

function PageControls({ page, pageCount, onPageChange, position }: {
  page: number;
  pageCount: number;
  onPageChange: (page: number) => void;
  position: 'Top' | 'Bottom';
}) {
  if (pageCount <= 1) return null;
  return <nav aria-label={`${position} ticket pagination`} className="flex flex-wrap items-center gap-3 text-sm text-primary-800">
    <button type="button" aria-label="Previous page" disabled={page === 1} onClick={() => onPageChange(page - 1)}
      className="min-h-10 rounded-lg border border-primary-200 bg-white px-3 font-semibold hover:bg-primary-50 disabled:cursor-not-allowed disabled:opacity-50">Previous</button>
    <span aria-live="polite" className="font-semibold">Page {page} of {pageCount}</span>
    <button type="button" aria-label="Next page" disabled={page === pageCount} onClick={() => onPageChange(page + 1)}
      className="min-h-10 rounded-lg border border-primary-200 bg-white px-3 font-semibold hover:bg-primary-50 disabled:cursor-not-allowed disabled:opacity-50">Next</button>
  </nav>;
}

/** What the assigned staff member added on the ticket: attachments and internal notes. */
function EvidenceCell({ item }: { item: QualityReviewTicketListItem }) {
  const files = item.ticket.filesCount ?? 0;
  const notes = item.ticket.notesCount;
  return <div className="space-y-1 text-xs">
    <p className={files ? 'font-semibold text-primary-900' : 'text-primary-500'}>
      <i className="ri-attachment-2 mr-1" aria-hidden="true" />{files ? plural(files, 'attachment') : 'No attachments'}</p>
    <p className={notes ? 'font-semibold text-primary-900' : 'text-primary-500'}>
      <i className="ri-sticky-note-line mr-1" aria-hidden="true" />{notes ? plural(notes, 'note') : 'No notes'}</p>
  </div>;
}

const ragTone: Record<Rag, string> = {
  red: 'border-red-200 bg-red-50 text-red-800',
  amber: 'border-amber-200 bg-amber-50 text-amber-900',
  green: 'border-emerald-200 bg-emerald-50 text-emerald-800',
  unrated: 'border-slate-200 bg-slate-50 text-slate-700',
};

function RagBadge({ rag }: { rag: Rag }) {
  return <span className={`inline-flex rounded-full border px-2.5 py-1 text-xs font-semibold capitalize ${ragTone[rag]}`}>{rag}</span>;
}

const actionClass = 'inline-flex min-h-10 items-center whitespace-nowrap rounded-lg px-4 text-sm font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500';

/** Opens the saved Quality review (audit) this row belongs to. */
function ReviewLink({ reviewId, learner }: { reviewId: string; learner: string | null | undefined }) {
  return <Link to={qualityReviewHref(reviewId)} aria-label={`Open Quality review for ${learner || 'this learner'}`}
    className={`${actionClass} border border-primary-300 bg-white text-primary-900 hover:bg-primary-50`}>Review</Link>;
}

function TicketRow({ item }: { item: QualityReviewTicketListItem }) {
  return <tr className="hover:bg-primary-50/40">
    <td className="px-4 py-4"><span className="block font-semibold text-primary-950">{item.ticket.publicId || 'Sync pending'}</span>
      <span className="mt-1 block text-xs text-primary-700">{item.ticket.status}</span></td>
    <td className="px-4 py-4"><span className="block text-primary-900">{item.learnerName}</span>
      <span className="mt-1 block text-xs text-primary-600">Meeting {dateLabel(item.meetingStartsAt)}</span></td>
    <td className="px-4 py-4 text-primary-900">{item.formTitle}</td>
    <td className="px-4 py-4 text-primary-900">{item.coachName}</td>
    <td className="px-4 py-4"><RagBadge rag={ticketRag(item.ticket)} /></td>
    <td className="px-4 py-4 text-primary-700">{item.ticket.assignedTo || 'Unassigned'}</td>
    <td className="px-4 py-4"><EvidenceCell item={item} /></td>
    <td className="px-4 py-4"><ReviewLink reviewId={item.reviewId} learner={item.learnerName} /></td>
    <td className="px-4 py-4"><Link to={qualityTicketHref(item.reviewId)}
      className={`${actionClass} bg-primary-950 text-white hover:bg-primary-800`}>Open ticket</Link></td>
  </tr>;
}

function ReviewRow({ record }: { record: QualityRecord }) {
  return <tr className="hover:bg-primary-50/40">
    <td className="px-4 py-4 text-primary-700">No ticket</td>
    <td className="px-4 py-4"><span className="block text-primary-900">{record.learnerName || 'Learner not recorded'}</span>
      <span className="mt-1 block text-xs text-primary-600">Reviewed {record.assessedOn}</span></td>
    <td className="px-4 py-4 text-primary-900">{record.formName}</td>
    <td className="px-4 py-4 text-primary-900">{record.subjectName}</td>
    <td className="px-4 py-4"><RagBadge rag={reviewRag(record)} /></td>
    <td className="px-4 py-4 text-primary-500">—</td>
    <td className="px-4 py-4 text-xs text-primary-500">No ticket</td>
    <td className="px-4 py-4"><ReviewLink reviewId={record.id} learner={record.learnerName} /></td>
    <td className="px-4 py-4 text-primary-500">—</td>
  </tr>;
}

type Attention = { key: string; count: number; text: string; tone: string; icon: string; go: () => void };

export default function TicketDashboard({ tickets, ticketLoading, ticketError, withoutTickets: withoutList, withoutLoading,
  withoutError, formType, filter, onFilter, search, onSearch, onRefresh }: {
  tickets: QualityReviewTicketListItem[];
  ticketLoading: boolean;
  ticketError: string;
  withoutTickets: QualityRecord[];
  withoutLoading: boolean;
  withoutError: string;
  formType: string;
  filter: TicketFilter;
  onFilter: (filter: TicketFilter) => void;
  search: string;
  onSearch: (search: string) => void;
  onRefresh: () => void;
}) {
  const [rag, setRag] = useState<RagFilter>('all');
  const [notes, setNotes] = useState<NotesFilter>('all');
  const [page, setPage] = useState(1);
  const listRef = useRef<HTMLElement>(null);
  useEffect(() => { setPage(1); }, [formType]);
  /** Summary cards and attention items jump to one clean view, so earlier filters never hide what was clicked. */
  const show = (view: TicketFilter, rating: RagFilter = 'all') => { onFilter(view); setRag(rating); setNotes('all'); setPage(1); };

  // A ticket created after the no-ticket list loaded must not count the same review twice.
  const ticketIds = new Set(tickets.map(item => item.reviewId));
  const matchingTickets = formType ? tickets.filter(item => qualityFormTypeLabel(item.formTitle) === formType) : tickets;
  const withoutTickets = withoutList.filter(record => !ticketIds.has(record.id)
    && (!formType || qualityFormTypeLabel(record.formName, record.formId) === formType));
  const counts: Record<QualityTicketBucket, number> = { open: 0, closed: 0, pending: 0, unavailable: 0, none: 0 };
  matchingTickets.forEach(item => { counts[qualityTicketBucket(item.ticket)] += 1; });
  const without = filter === 'none';
  const reviews = filter === 'reviews';
  const showTickets = !without;
  const showWithout = without || reviews;
  const scopeTickets = matchingTickets.filter(item => filter === 'all' || reviews || qualityTicketBucket(item.ticket) === filter);
  const scopeWithout = showWithout ? withoutTickets : [];
  const ragCounts = emptyRag();
  (showTickets ? scopeTickets.map(item => ticketRag(item.ticket)) : []).concat(scopeWithout.map(reviewRag))
    .forEach(value => { ragCounts[value] += 1; });
  // Every completed review counted once by its current rating, whether or not it has a ticket.
  const reviewCounts = emptyRag();
  matchingTickets.map(item => ticketRag(item.ticket)).concat(withoutTickets.map(reviewRag)).forEach(value => { reviewCounts[value] += 1; });
  const allReviews = matchingTickets.length + withoutTickets.length;

  const needle = search.trim().toLowerCase();
  const notesApply = !without && !reviews;
  const visibleTickets = showTickets ? scopeTickets.filter(item => {
    const matchesSearch = [item.ticket.publicId, item.formTitle, item.coachName, item.learnerName]
      .join(' ').toLowerCase().includes(needle);
    return matchesSearch && (rag === 'all' || ticketRag(item.ticket) === rag)
      && (!notesApply || notes === 'all' || (notes === 'has' ? item.ticket.notesCount > 0 : item.ticket.notesCount === 0));
  }) : [];
  const visibleWithout = scopeWithout.filter(item =>
    [item.id, item.formName, item.subjectName, item.learnerName, item.auditor]
      .join(' ').toLowerCase().includes(needle) && (rag === 'all' || reviewRag(item) === rag));
  const visibleCount = visibleTickets.length + visibleWithout.length;
  const pageCount = Math.max(1, Math.ceil(visibleCount / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  useEffect(() => { setPage(value => Math.min(value, pageCount)); }, [pageCount]);
  const changePage = (nextPage: number) => {
    setPage(nextPage);
    listRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
  };
  const firstIndex = (currentPage - 1) * PAGE_SIZE;
  const lastIndex = Math.min(firstIndex + PAGE_SIZE, visibleCount);
  const pageTickets = visibleTickets.slice(firstIndex, lastIndex);
  const pageWithout = visibleWithout.slice(
    Math.max(0, firstIndex - visibleTickets.length), Math.max(0, lastIndex - visibleTickets.length));
  // "Without a ticket" is derived from the ticket index, so it needs that index too.
  const activeLoading = ticketLoading || (showWithout && withoutLoading);
  const activeError = ticketError || (showWithout && withoutError) || '';
  const scope = (showTickets ? scopeTickets.length : 0) + scopeWithout.length;
  const ticketsPending = ticketLoading || !!ticketError;
  const reviewsPending = ticketsPending || withoutLoading || !!withoutError;
  const viewName = without ? 'reviews without tickets' : reviews ? 'completed reviews' : 'Quality tickets';

  const openWith = (rating: Rag) => matchingTickets.filter(item => qualityTicketBucket(item.ticket) === 'open' && ticketRag(item.ticket) === rating).length;
  const attention: Attention[] = [
    { key: 'red', count: openWith('red'), text: 'open tickets still have a Red rating', tone: 'border-red-200 bg-red-50 text-red-900', icon: 'ri-error-warning-line', go: () => show('open', 'red') },
    { key: 'amber', count: openWith('amber'), text: 'open tickets still have an Amber rating', tone: 'border-amber-200 bg-amber-50 text-amber-950', icon: 'ri-alert-line', go: () => show('open', 'amber') },
    { key: 'cleared', count: openWith('green'), text: 'open tickets are now Green and can be closed', tone: 'border-emerald-200 bg-emerald-50 text-emerald-900', icon: 'ri-checkbox-circle-line', go: () => show('open', 'green') },
    { key: 'sync', count: counts.pending + counts.unavailable, text: 'tickets are still syncing or unavailable', tone: 'border-slate-200 bg-slate-50 text-slate-800', icon: 'ri-refresh-line', go: () => show(counts.pending ? 'pending' : 'unavailable') },
  ].filter(item => item.count > 0);

  const cardClass = (active: boolean) => `min-h-24 w-full rounded-2xl border p-4 text-left transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 ${active
    ? 'border-primary-950 bg-primary-50 ring-2 ring-primary-950/10' : 'border-primary-100 bg-white hover:bg-primary-50'}`;

  return <div className="space-y-5">
    <section aria-label="What needs you now" className="rounded-2xl border border-primary-100 bg-white p-4 sm:p-5">
      <h2 className="font-heading text-lg font-bold text-primary-950">What needs you now</h2>
      {ticketLoading ? <p role="status" className="mt-2 text-sm text-primary-700">Checking tickets…</p>
        : ticketError ? <p className="mt-2 text-sm text-primary-700">Tickets could not be checked. Use Refresh to try again.</p>
          : attention.length ? <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {attention.map(item => <button key={item.key} type="button" onClick={item.go}
              className={`flex min-h-16 items-center gap-3 rounded-xl border p-4 text-left text-sm font-semibold hover:brightness-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 ${item.tone}`}>
              <i className={`${item.icon} text-2xl`} aria-hidden="true" />
              <span className="min-w-0 flex-1"><strong className="mr-1 text-xl">{item.count}</strong>{item.text}</span>
              <span aria-hidden="true">Show →</span>
            </button>)}
          </div>
            : <p className="mt-2 flex items-center gap-2 text-sm font-semibold text-emerald-800"><i className="ri-checkbox-circle-line text-xl" aria-hidden="true" />Nothing needs you right now. There are no open tickets with Red or Amber.</p>}
    </section>

    <div className="grid gap-3 md:grid-cols-3" aria-label="Ticket status summary">
      {([
        ['all', 'All tickets', 'Every Quality ticket', matchingTickets.length, 'ri-file-list-3-line'],
        ['open', 'Open tickets', 'Waiting for the Quality Team to close', counts.open, 'ri-time-line'],
        ['closed', 'Closed tickets', 'Follow-up finished', counts.closed, 'ri-checkbox-circle-line'],
      ] as const).map(([value, title, subtitle, count, icon]) => <button key={value} type="button"
        aria-pressed={filter === value && rag === 'all'} onClick={() => show(value)}
        className={`flex items-start gap-3 ${cardClass(filter === value && rag === 'all')}`}>
        <span className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-primary-50 text-xl text-primary-700"><i className={icon} aria-hidden="true" /></span>
        <span className="min-w-0 flex-1"><strong className="block text-sm text-primary-950">{title}</strong><small className="mt-1 block text-xs text-primary-600">{subtitle}</small></span>
        <span className="rounded-full bg-primary-50 px-2.5 py-1 text-sm font-bold text-primary-800">{ticketsPending ? '—' : count}</span>
      </button>)}
    </div>

    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5" aria-label="Review rating summary">
      {([
        ['all', 'All completed reviews', 'With or without a ticket', allReviews, 'text-teal-700', () => show('reviews'), reviews && rag === 'all'],
        ['red', 'Red', 'Reviews with at least one Red', reviewCounts.red, 'text-red-600', () => show('reviews', 'red'), reviews && rag === 'red'],
        ['amber', 'Amber', 'Reviews with Amber but no Red', reviewCounts.amber, 'text-amber-700', () => show('reviews', 'amber'), reviews && rag === 'amber'],
        ['green', 'Green', 'Reviews with no Red or Amber', reviewCounts.green, 'text-emerald-700', () => show('reviews', 'green'), reviews && rag === 'green'],
        ['none', 'Without a ticket', 'Completed reviews that have no ticket', withoutTickets.length, 'text-primary-800', () => show('none'), without && rag === 'all'],
      ] as const).map(([key, label, subtitle, value, tone, go, active]) => <button key={key} type="button"
        aria-pressed={active} onClick={go} className={`flex flex-col items-start ${cardClass(active)}`}>
        <span className="text-xs font-semibold uppercase tracking-wide text-primary-600">{label}</span>
        <span className={`mt-2 text-2xl font-bold ${tone}`}>{reviewsPending ? '—' : value}</span>
        <span className="mt-1 text-xs text-primary-500">{subtitle}</span>
      </button>)}
    </div>

    <section aria-label="Quality ticket filters" className="space-y-4 rounded-2xl border border-primary-100 bg-white p-4 sm:p-5">
      <div className="flex flex-wrap items-end gap-3">
        <label className="min-w-[240px] flex-1 text-xs font-semibold text-primary-900">Search tickets and reviews
          <input type="search" value={search} onChange={event => { onSearch(event.target.value); setPage(1); }}
            placeholder="Ticket ID, form, coach or learner"
            className="mt-2 h-10 w-full rounded-xl border border-primary-200 bg-white px-3 text-sm font-normal focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500" />
        </label>
        <button type="button" onClick={onRefresh} className="h-10 rounded-xl border border-primary-200 px-4 text-sm font-semibold text-primary-800 hover:bg-primary-50">Refresh</button>
      </div>
      <div className="rounded-2xl border border-primary-100 bg-[#faf9fd] p-4">
        <p className="text-xs font-semibold uppercase tracking-wide text-primary-600">Filter by rating</p>
        <p className="mt-1 text-xs text-primary-500">Uses each review's current rating.</p>
        <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Review RAG filters">
          {(['all', 'red', 'amber', 'green', 'unrated'] as const).filter(value => value !== 'unrated' || ragCounts.unrated > 0 || rag === value)
            .map(value => <button key={value} type="button" aria-pressed={rag === value} onClick={() => { setRag(value); setPage(1); }}
              className={`min-h-10 rounded-lg border px-3 py-2 text-xs font-semibold capitalize ${rag === value
                ? 'border-primary-950 bg-primary-950 text-white' : 'border-primary-200 bg-white text-primary-900 hover:bg-primary-50'}`}>
              {value === 'all' ? 'All reviews' : value} <span className="ml-1 rounded-full bg-primary-50 px-1.5 py-0.5 text-primary-800">{value === 'all' ? scope : ragCounts[value]}</span>
            </button>)}
        </div>
        {notesApply && <div className="mt-4 border-t border-primary-100 pt-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-primary-600">Internal notes</p>
          <p className="mt-1 text-xs text-primary-500">Notes the Quality Team added to the ticket.</p>
          <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Internal note filters">
            {(['all', 'has', 'missing'] as const).map(value => <button key={value} type="button" aria-pressed={notes === value} onClick={() => { setNotes(value); setPage(1); }}
              className={`min-h-10 rounded-lg border px-3 py-2 text-xs font-semibold ${notes === value
                ? 'border-primary-950 bg-primary-950 text-white' : 'border-primary-200 bg-white text-primary-900 hover:bg-primary-50'}`}>
              {value === 'all' ? 'All' : value === 'has' ? 'Has notes' : 'Missing notes'}
              <span className="ml-1 rounded-full bg-primary-50 px-1.5 py-0.5 text-primary-800">{value === 'all' ? scopeTickets.length
                : scopeTickets.filter(item => value === 'has' ? item.ticket.notesCount > 0 : item.ticket.notesCount === 0).length}</span>
            </button>)}
          </div>
        </div>}
        {(counts.pending > 0 || counts.unavailable > 0 || filter === 'pending' || filter === 'unavailable') && <div className="mt-4 border-t border-primary-100 pt-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-primary-600">Other views</p>
          <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Other ticket views">
            {([
              ['pending', 'Syncing', counts.pending],
              ...(counts.unavailable > 0 || filter === 'unavailable' ? [['unavailable', 'Unavailable tickets', counts.unavailable]] : []),
            ] as Array<[TicketFilter, string, number]>).map(([value, label, count]) => <button key={value} type="button"
              aria-pressed={filter === value} onClick={() => show(value)}
              className={`min-h-10 rounded-lg border px-3 py-2 text-xs font-semibold ${filter === value
                ? 'border-primary-950 bg-primary-950 text-white' : 'border-primary-200 bg-white text-primary-900 hover:bg-primary-50'}`}>
              {label} <span className="ml-1 rounded-full bg-primary-50 px-1.5 py-0.5 text-primary-800">{count}</span>
            </button>)}
          </div>
        </div>}
      </div>
    </section>

    {activeLoading && <p role="status" className="rounded-xl border border-primary-100 bg-white p-5 text-sm text-primary-700">Loading {viewName}…</p>}
    {activeError && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-5 text-sm text-red-800">{activeError}</p>}
    {!activeLoading && !activeError && <section ref={listRef} aria-label={without ? 'Reviews without tickets' : reviews ? 'Completed reviews' : 'Quality ticket list'}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <p role="status" className="text-xs font-semibold text-primary-700">{visibleCount ? firstIndex + 1 : 0}–{lastIndex} of {visibleCount} matching · {scope} in this view</p>
        <PageControls page={currentPage} pageCount={pageCount} onPageChange={changePage} position="Top" />
      </div>
      <div className="overflow-x-auto rounded-2xl border border-primary-100 bg-white">
        <table aria-label={without ? 'Reviews without tickets table' : reviews ? 'Completed reviews table' : 'Quality tickets table'} className="w-full min-w-[1040px] text-left text-sm">
          <thead className="bg-[#faf9fd] text-xs font-semibold text-primary-700"><tr>
            <th scope="col" className="px-4 py-3">Ticket</th><th scope="col" className="px-4 py-3">Learner</th>
            <th scope="col" className="px-4 py-3">Quality form</th><th scope="col" className="px-4 py-3">Coach</th>
            <th scope="col" className="px-4 py-3">Rating</th><th scope="col" className="px-4 py-3">Assigned</th>
            <th scope="col" className="px-4 py-3">Evidence</th><th scope="col" className="px-4 py-3">Review</th>
            <th scope="col" className="px-4 py-3">Follow-up</th>
          </tr></thead>
          <tbody className="divide-y divide-primary-100">
            {pageTickets.map(item => <TicketRow key={item.reviewId} item={item} />)}
            {pageWithout.map(record => <ReviewRow key={record.id} record={record} />)}
          </tbody>
        </table>
        {visibleCount === 0 && <p className="p-5 text-sm text-primary-700">No {viewName} match these filters.</p>}
      </div>
      <div className="mt-3 flex justify-end"><PageControls page={currentPage} pageCount={pageCount} onPageChange={changePage} position="Bottom" /></div>
    </section>}
  </div>;
}
