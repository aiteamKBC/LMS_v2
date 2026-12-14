import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertCircle, AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, Paperclip, RefreshCw, Search, StickyNote, type LucideIcon } from 'lucide-react';
import styles from './page.module.css';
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
  return <nav aria-label={`${position} ticket pagination`} className={styles.pagination}>
    <button type="button" aria-label="Previous page" disabled={page === 1} onClick={() => onPageChange(page - 1)}
      className={styles.secondaryButton}><ChevronLeft size={14} aria-hidden="true" />Previous</button>
    <span aria-live="polite" className="font-semibold">Page {page} of {pageCount}</span>
    <button type="button" aria-label="Next page" disabled={page === pageCount} onClick={() => onPageChange(page + 1)}
      className={styles.secondaryButton}>Next<ChevronRight size={14} aria-hidden="true" /></button>
  </nav>;
}

/** What the assigned staff member added on the ticket: attachments and internal notes. */
function EvidenceCell({ item }: { item: QualityReviewTicketListItem }) {
  const files = item.ticket.filesCount ?? 0;
  const notes = item.ticket.notesCount;
  return <div className={styles.evidence}>
    <p data-present={files > 0}>
      <Paperclip size={13} aria-hidden="true" />{files ? plural(files, 'attachment') : 'No attachments'}</p>
    <p data-present={notes > 0}>
      <StickyNote size={13} aria-hidden="true" />{notes ? plural(notes, 'note') : 'No notes'}</p>
  </div>;
}

function RagBadge({ rag }: { rag: Rag }) {
  return <span className={`${styles.ragBadge} ${styles[rag]}`}>{rag}</span>;
}

/** Opens the saved Quality review (audit) this row belongs to. */
function ReviewLink({ reviewId, learner }: { reviewId: string; learner: string | null | undefined }) {
  return <Link to={qualityReviewHref(reviewId)} aria-label={`Open Quality review for ${learner || 'this learner'}`}
    className={styles.secondaryButton}>Review</Link>;
}

function TicketRow({ item }: { item: QualityReviewTicketListItem }) {
  return <tr>
    <td><span className="block font-semibold text-primary-950">{item.ticket.publicId || 'Sync pending'}</span>
      <span className="mt-1 block text-xs text-primary-700">{item.ticket.status}</span></td>
    <td><span className="block text-primary-900">{item.learnerName}</span>
      <span className="mt-1 block text-xs text-primary-600">Meeting {dateLabel(item.meetingStartsAt)}</span></td>
    <td>{item.formTitle}</td>
    <td>{item.coachName}</td>
    <td><RagBadge rag={ticketRag(item.ticket)} /></td>
    <td>{item.ticket.assignedTo || 'Unassigned'}</td>
    <td><EvidenceCell item={item} /></td>
    <td><ReviewLink reviewId={item.reviewId} learner={item.learnerName} /></td>
    <td><Link to={qualityTicketHref(item.reviewId)}
      className={styles.primaryButton}>Open ticket</Link></td>
  </tr>;
}

function ReviewRow({ record }: { record: QualityRecord }) {
  return <tr>
    <td>No ticket</td>
    <td><span className="block text-primary-900">{record.learnerName || 'Learner not recorded'}</span>
      <span className="mt-1 block text-xs text-primary-600">Reviewed {record.assessedOn}</span></td>
    <td>{record.formName}</td>
    <td>{record.subjectName}</td>
    <td><RagBadge rag={reviewRag(record)} /></td>
    <td>—</td>
    <td>No ticket</td>
    <td><ReviewLink reviewId={record.id} learner={record.learnerName} /></td>
    <td>—</td>
  </tr>;
}

type Attention = { key: string; count: number; text: string; tone: string; icon: LucideIcon };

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
  /** Changing the table view clears filters from the previous view. */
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
    { key: 'red', count: openWith('red'), text: 'open tickets still have a Red rating', tone: styles.red, icon: AlertCircle },
    { key: 'amber', count: openWith('amber'), text: 'open tickets still have an Amber rating', tone: styles.amber, icon: AlertTriangle },
    { key: 'cleared', count: openWith('green'), text: 'open tickets are now Green and can be closed', tone: styles.green, icon: CheckCircle2 },
    { key: 'sync', count: counts.pending + counts.unavailable, text: 'tickets are still syncing or unavailable', tone: styles.unrated, icon: RefreshCw },
  ].filter(item => item.count > 0);

  return <div className={styles.dashboard}>
    <section aria-label="What needs you now" className={styles.attention}>
      <h2 className={styles.sectionTitle}>What needs you now</h2>
      {ticketLoading ? <p role="status" className="mt-2 text-sm text-primary-700">Checking tickets…</p>
        : ticketError ? <p className="mt-2 text-sm text-primary-700">Tickets could not be checked. Use Refresh to try again.</p>
          : attention.length ? <div className={styles.attentionCards}>
            {attention.map(({ icon: Icon, ...item }) => <div key={item.key}
              className={`${styles.attentionCard} ${item.tone}`}>
              <Icon size={22} aria-hidden="true" />
              <span className="min-w-0 flex-1"><strong className="mr-1 text-xl">{item.count}</strong>{item.text}</span>
            </div>)}
          </div>
            : <p className="mt-2 flex items-center gap-2 text-sm font-semibold text-emerald-800"><CheckCircle2 size={20} aria-hidden="true" />Nothing needs you right now. There are no open tickets with Red or Amber.</p>}
    </section>

    <div className={styles.ratingCards} aria-label="Review rating summary">
      {([
        ['all', 'All completed reviews', 'With or without a ticket', allReviews, styles.total],
        ['red', 'Red', 'Reviews with at least one Red', reviewCounts.red, styles.red],
        ['amber', 'Amber', 'Reviews with Amber but no Red', reviewCounts.amber, styles.amber],
        ['green', 'Green', 'Reviews with no Red or Amber', reviewCounts.green, styles.green],
        ['none', 'Without a ticket', 'Completed reviews that have no ticket', withoutTickets.length, styles.noTicket],
      ] as const).map(([key, label, subtitle, value, tone]) => <div key={key} className={`${styles.ratingCard} ${tone}`}>
        <span className={styles.filterLabel}>{label}</span>
        <span className={styles.ratingValue}>{reviewsPending ? '—' : value}</span>
        <span className={styles.muted}>{subtitle}</span>
      </div>)}
    </div>

    <section aria-label="Quality ticket filters" className={styles.filters}>
      <div className={styles.searchRow}>
        <label className={styles.searchField}>Search tickets and reviews
          <span className={styles.searchInput}><Search size={17} aria-hidden="true" /><input type="search" value={search} onChange={event => { onSearch(event.target.value); setPage(1); }}
            placeholder="Ticket ID, form, coach or learner"
            className={styles.input} /></span>
        </label>
        <button type="button" onClick={onRefresh} className={styles.secondaryButton}><RefreshCw size={15} aria-hidden="true" />Refresh</button>
      </div>
      <div className={styles.filterBody}>
        <p className={styles.filterLabel}>View</p>
        <div className={styles.chips} role="group" aria-label="Ticket view filters">
          {([
            ['all', 'All tickets'], ['open', 'Open tickets'], ['closed', 'Closed tickets'],
            ['reviews', 'All completed reviews'], ['none', 'Without a ticket'],
          ] as const).map(([value, label]) => <button key={value} type="button" aria-pressed={filter === value}
            onClick={() => show(value)} className={styles.chip}>{label}</button>)}
        </div>
        <div className={styles.filterGroup}>
          <p className={styles.filterLabel}>Filter by rating</p>
          <p className={styles.muted}>Uses each review's current rating.</p>
          <div className={styles.chips} role="group" aria-label="Review RAG filters">
            {(['all', 'red', 'amber', 'green', 'unrated'] as const).filter(value => value !== 'unrated' || ragCounts.unrated > 0 || rag === value)
              .map(value => <button key={value} type="button" aria-pressed={rag === value} onClick={() => { setRag(value); setPage(1); }}
                className={styles.chip}>
                {value === 'all' ? 'All reviews' : value} <span className={styles.chipCount}>{value === 'all' ? scope : ragCounts[value]}</span>
              </button>)}
          </div>
        </div>
        {notesApply && <div className={styles.filterGroup}>
          <p className={styles.filterLabel}>Internal notes</p>
          <p className={styles.muted}>Notes the Quality Team added to the ticket.</p>
          <div className={styles.chips} role="group" aria-label="Internal note filters">
            {(['all', 'has', 'missing'] as const).map(value => <button key={value} type="button" aria-pressed={notes === value} onClick={() => { setNotes(value); setPage(1); }}
              className={styles.chip}>
              {value === 'all' ? 'All' : value === 'has' ? 'Has notes' : 'Missing notes'}
              <span className={styles.chipCount}>{value === 'all' ? scopeTickets.length
                : scopeTickets.filter(item => value === 'has' ? item.ticket.notesCount > 0 : item.ticket.notesCount === 0).length}</span>
            </button>)}
          </div>
        </div>}
        {(counts.pending > 0 || counts.unavailable > 0 || filter === 'pending' || filter === 'unavailable') && <div className={styles.filterGroup}>
          <p className={styles.filterLabel}>Other views</p>
          <div className={styles.chips} role="group" aria-label="Other ticket views">
            {([
              ['pending', 'Syncing', counts.pending],
              ...(counts.unavailable > 0 || filter === 'unavailable' ? [['unavailable', 'Unavailable tickets', counts.unavailable]] : []),
            ] as Array<[TicketFilter, string, number]>).map(([value, label, count]) => <button key={value} type="button"
              aria-pressed={filter === value} onClick={() => show(value)}
              className={styles.chip}>
              {label} <span className={styles.chipCount}>{count}</span>
            </button>)}
          </div>
        </div>}
      </div>
    </section>

    {activeLoading && <p role="status" className={styles.notice}>Loading {viewName}…</p>}
    {activeError && <p role="alert" className={`${styles.notice} ${styles.errorNotice} ${styles.red}`}>{activeError}</p>}
    {!activeLoading && !activeError && <section ref={listRef} aria-label={without ? 'Reviews without tickets' : reviews ? 'Completed reviews' : 'Quality ticket list'}>
      <div className={styles.resultsHeading}>
        <p role="status" className="text-xs font-semibold text-primary-700">{visibleCount ? firstIndex + 1 : 0}–{lastIndex} of {visibleCount} matching · {scope} in this view</p>
        <PageControls page={currentPage} pageCount={pageCount} onPageChange={changePage} position="Top" />
      </div>
      <div className={styles.tableWrap} tabIndex={0} role="region" aria-label="Scrollable ticket results">
        <table aria-label={without ? 'Reviews without tickets table' : reviews ? 'Completed reviews table' : 'Quality tickets table'} className={styles.table}>
          <thead><tr>
            <th scope="col">Ticket</th><th scope="col">Learner</th>
            <th scope="col">Quality form</th><th scope="col">Coach</th>
            <th scope="col">Rating</th><th scope="col">Assigned</th>
            <th scope="col">Evidence</th><th scope="col">Review</th>
            <th scope="col">Follow-up</th>
          </tr></thead>
          <tbody>
            {pageTickets.map(item => <TicketRow key={item.reviewId} item={item} />)}
            {pageWithout.map(record => <ReviewRow key={record.id} record={record} />)}
          </tbody>
        </table>
        {visibleCount === 0 && <p className="p-5 text-sm text-primary-700">No {viewName} match these filters.</p>}
      </div>
      <div className={styles.bottomPagination}><PageControls page={currentPage} pageCount={pageCount} onPageChange={changePage} position="Bottom" /></div>
    </section>}
  </div>;
}
