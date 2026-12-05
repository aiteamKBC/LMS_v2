import { RecordingLink, RecordingButton } from '@/components/feature/RecordingControls';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, CalendarDays, ChevronDown, CircleCheck, Clock3, ClipboardCheck, FileCheck2, FileText, Layers3, RefreshCw, Search, SlidersHorizontal, UserRound, UsersRound } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { qualityReviews, qualityForms, qualityReviewTickets, qualityTicketBucket, invalidateQualityReviews, type QualityReviewTicket, type QualitySummary, type ReviewList, type QualityFormCard } from '@/api/coachingQualityReviews';
import FeedbackTicketPanel from '@/pages/dashboard/components/FeedbackTicketPanel';
import QualityModal from './QualityModal';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import RecordingSelect from './RecordingSelect';
import { curriculumNavItems } from '@/mocks/navigation';
import { CALENDAR_TIME_ZONES } from '@/pages/curriculum/recordings/utils';
import { meetingDate } from './model';
import { readQualityLocation, writeQualityLocation } from './qualityLocation';
import QualityPdfActions from './QualityPdfActions';
import { suggestQualityType } from './qualityReviewType';
import { addDays, todayIso } from '@/pages/curriculum/recordings/utils';
import styles from './QualityReviewsPage.module.css';
const QualityReviewDialog = lazy(() => import('./QualityReviewDialog'));
const control = 'min-w-0 w-full rounded-lg border border-background-200 bg-white px-3 py-2 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500';
const button = 'inline-flex items-center justify-center gap-2 rounded-lg border border-primary-200 bg-white px-3 py-2 text-sm font-semibold text-primary-700 disabled:opacity-50';

function ticketSummary(ticket?: QualityReviewTicket) {
  if (!ticket) return 'No ticket';
  if (qualityTicketBucket(ticket) === 'unavailable') return 'Ticket unavailable';
  const notes = `${ticket.notesCount} internal note${ticket.notesCount === 1 ? '' : 's'}`;
  return `${ticket.publicId || 'Sync pending'} · ${ticket.status} · ${notes}${ticket.assignedTo ? ` · ${ticket.assignedTo}` : ''}`
    + (ticket.concernCleared ? ' · Audit no longer has a Red or Amber rating' : '');
}

export default function QualityReviewsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const [params, setParams] = useSearchParams();
  const { filters: location, review: requestedReview, invalidReview } = readQualityLocation(params);
  const { start, end, coachEmail, status, search, timeZone, reviewType = '', pdf = '' } = location;
  const applied = useMemo(() => ({ start, end, coachEmail, status, search, timeZone, reviewType, pdf }), [start, end, coachEmail, status, search, timeZone, reviewType, pdf]);
  const writeLocation = (filters: typeof applied, review = '') => {
    const next = writeQualityLocation(filters, review);
    if (embedded) next.set('view', 'checks');
    return next;
  };
  const [filters, setFilters] = useState(applied);
  const [formCards, setFormCards] = useState<QualityFormCard[]>([]), [catalogError, setCatalogError] = useState('');
  useEffect(() => {
    const controller = new AbortController(); setCatalogError('');
    void qualityForms(controller.signal).then(value => { if (!controller.signal.aborted) setFormCards(value.forms); })
      .catch(reason => { if (!controller.signal.aborted) setCatalogError(reason instanceof Error ? reason.message : 'Form names could not be loaded.'); });
    return () => controller.abort();
  }, []);
  const [moreFilters, setMoreFilters] = useState(false);
  const [filterError, setFilterError] = useState('');
  const listKey = JSON.stringify(applied);
  const [rows, setRows] = useState<QualitySummary[]>([]), [coaches, setCoaches] = useState<ReviewList['coaches']>([]);
  // Drafts too: a completed audit saved back to draft keeps a visible, manageable ticket.
  const idsKey = rows.map(row => row.id).sort().join(',');
  const [ticketState, setTicketState] = useState<{ key: string; tickets: Record<string, QualityReviewTicket>; error: string } | null>(null);
  const [ticketEpoch, setTicketEpoch] = useState(0);
  const [selectedTicket, setSelectedTicket] = useState<string | null>(null);
  const [ticketDirty, setTicketDirty] = useState(false), [ticketBusy, setTicketBusy] = useState(false);
  useEffect(() => {
    if (!idsKey) return;
    let active = true;
    void qualityReviewTickets(idsKey.split(',')).then(tickets => {
      if (active) setTicketState({ key: idsKey, tickets, error: '' });
    }).catch(reason => {
      if (active) setTicketState({ key: idsKey, tickets: {}, error: reason instanceof Error ? reason.message : 'Quality tickets could not be loaded.' });
    });
    return () => { active = false; };
  }, [idsKey, ticketEpoch]);
  const tickets = ticketState?.key === idsKey && !ticketState.error ? ticketState.tickets : null;
  const [page, setPage] = useState({ key: listKey, offset: 0 }), [next, setNext] = useState<number | null>(null), [epoch, setEpoch] = useState(0);
  const offset = page.key === listKey ? page.offset : 0;
  useEffect(() => { setPage({ key: listKey, offset: 0 }); }, [listKey]);
  const [loading, setLoading] = useState(true), [error, setError] = useState(''), [selected, setSelected] = useState(requestedReview);
  const dirty = useRef(false), pendingSave = useRef(false), acceptedLocation = useRef(params.toString());
  const reportDirty = useCallback((value: boolean) => { dirty.current = value; }, []);
  const reportBusy = useCallback((value: boolean) => { pendingSave.current = value; }, []);
  useEffect(() => { setFilters(applied); }, [applied]);
  useEffect(() => {
    if (selected !== requestedReview) {
      if (pendingSave.current || (dirty.current && !window.confirm('Discard the unsaved changes to this review?'))) {
        setParams(new URLSearchParams(acceptedLocation.current)); return;
      }
      dirty.current = false; setSelected(requestedReview);
    }
    acceptedLocation.current = params.toString();
  }, [params, requestedReview, selected, setParams]);
  useEffect(() => {
    const abort = new AbortController(); setLoading(true); setError('');
    if (!offset) { setRows([]); setNext(null); }
    void qualityReviews(applied, offset, abort.signal).then(value => {
      if (abort.signal.aborted) return;
      setRows(current => offset ? [...new Map([...current, ...value.reviews].map(row => [row.id, row])).values()] : value.reviews);
      setCoaches(value.coaches); setNext(value.nextOffset);
    }).catch(reason => { if (!abort.signal.aborted) { setError(reason instanceof Error ? reason.message : 'Reviews could not be loaded.'); if (!offset) setRows([]); } })
      .finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [applied, offset, epoch]);
  const refresh = () => { invalidateQualityReviews(); setPage({ key: listKey, offset: 0 }); setEpoch(value => value + 1); };
  const applyFilters = (next: typeof applied) => {
    const days = (Date.parse(`${next.end}T12:00:00Z`) - Date.parse(`${next.start}T12:00:00Z`)) / 86400000;
    if (!Number.isFinite(days) || days < 0 || days > 365) { setFilterError('Choose a valid period of up to 366 days, with To on or after From.'); setMoreFilters(true); return; }
    setFilterError(''); setParams(writeLocation(next));
  };
  const apply = (event: React.FormEvent) => { event.preventDefault(); applyFilters(filters); };
  const quick = (patch: Partial<typeof applied>) => applyFilters({ ...filters, ...patch });
  const reset = () => { const end = todayIso(applied.timeZone); setFilterError(''); setParams(writeLocation({ start: addDays(end, -30), end, timeZone: applied.timeZone, coachEmail: '', search: '', status: '', reviewType: '', pdf: '' })); };
  const loadedStats = [
    { label: 'Reviews loaded', count: rows.length, icon: Layers3 },
    { label: 'Completed', count: rows.filter(row => row.status === 'completed').length, icon: CircleCheck },
    { label: 'Drafts', count: rows.filter(row => row.status === 'draft').length, icon: Clock3 },
    { label: 'Saved PDFs', count: rows.filter(row => row.pdfVersion).length, icon: FileCheck2 },
  ];
  const content = <main id={embedded ? 'main-content' : undefined} className={styles.page}>
      <div className={styles.pageLinks}><RecordingLink className="inline-flex items-center gap-2 text-sm font-semibold text-primary-700" to="/curriculum/coaching-recordings"><ArrowLeft size={16} />Coach meetings calendar</RecordingLink><RecordingLink className={button} to={`/curriculum/quality/forms${reviewType ? `?type=${reviewType}` : ''}`}>Edit quality forms</RecordingLink></div>
      {invalidReview && <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm">This saved review link is invalid. <RecordingButton type="button" className={`${button} ml-2`} onClick={() => setParams(writeLocation(applied))}>Close invalid review link</RecordingButton></div>}
      <header className={styles.hero}>
        <div className={styles.heroCopy}>
          <p className={styles.eyebrow}>Quality assurance</p>
          <h1>Quality Checks</h1>
          <p className={styles.heroSubtitle}>Reviewing evidence, recordings, and actions in one place.</p>
        </div>
        <img className={styles.heroVisual} src={`${import.meta.env.BASE_URL}assets/executive-overview-banner.webp`}
          width={1200} height={800} alt="" aria-hidden="true" decoding="async" />
      </header>
      <section aria-label="Loaded review summary" className={styles.stats}>
        {loadedStats.map(({ label, count, icon: Icon }) => <div className={styles.stat} key={label}>
          <span className={styles.statIcon}><Icon size={23} aria-hidden="true" /></span>
          <strong>{loading && !rows.length ? '—' : error && !rows.length ? '—' : count}</strong><span>{label}</span><small>Current loaded reviews</small>
        </div>)}
      </section>
      <section aria-label="Quick review filters" className={`${styles.filters} rounded-xl border border-background-200 bg-background-50`}>
        <div className={styles.filterToolbar}>
        <div role="group" aria-label="Review completion" className={styles.completionButtons}>
          {[['','All saved reviews'],['completed','Completed'],['draft','Drafts']].map(([value,label]) => <RecordingButton key={value} className={styles.completionButton} aria-pressed={status === value && !pdf} disabled={loading} onClick={() => quick({ status: value, pdf: '' })}>{label}</RecordingButton>)}<RecordingButton className={styles.completionButton} aria-pressed={pdf === 'available'} disabled={loading} onClick={() => quick({ pdf: 'available', status: '' })}>With PDF</RecordingButton>
        </div>
        <RecordingButton className={button} disabled={loading} onClick={refresh}><RefreshCw size={15} aria-hidden="true" />Refresh reviews</RecordingButton>
        </div>
        {catalogError && <p role="alert" className="text-xs text-amber-900">{catalogError} Saved reviews remain available.</p>}
      <form noValidate onSubmit={apply} className={styles.filterForm}>
        {filterError && <p role="alert" className="text-sm text-rose-800">{filterError}</p>}
        <div className={styles.fields}>
        <label className={styles.field}>Quality form<RecordingSelect ariaLabel="Quality form filter" value={reviewType} disabled={loading} onChange={value => quick({ reviewType: value })}
          options={[{ value: '', label: 'All forms' }, ...formCards.map(card => ({ value: card.reviewType, label: card.title })),
            ...(reviewType && !formCards.some(card => card.reviewType === reviewType) && !['MCM','PR'].includes(reviewType) ? [{ value: reviewType, label: 'Selected saved form' }] : []),
            { value: 'MCM', label: 'MCM · Previous form', group: 'Previous portfolio reviews' },
            { value: 'PR', label: 'PR · Previous form', group: 'Previous portfolio reviews' },
          ].filter((option, index, options) => options.findIndex(row => row.value === option.value) === index)} /></label>
        <label className={styles.field}>Learner or meeting<span className={styles.searchInput}><Search size={16} aria-hidden="true" /><input type="search" placeholder="Search a learner or meeting title" maxLength={200} className={control} value={filters.search} onChange={event => setFilters({ ...filters, search: event.target.value })} /></span></label>
        <div className={styles.actions}>
        <RecordingButton variant="primary" type="submit" className={`${button} bg-primary-600 text-white`} disabled={loading}>Apply filters</RecordingButton>
        <RecordingButton type="button" className={`${button} ${styles.moreButton}`} aria-expanded={moreFilters} aria-controls="quality-extra-filters" onClick={() => setMoreFilters(value => !value)}><SlidersHorizontal size={15} aria-hidden="true" />{moreFilters ? 'Fewer filters' : 'More filters'}<ChevronDown size={14} aria-hidden="true" className={moreFilters ? styles.chevronOpen : ''} /></RecordingButton>
        </div>
        </div>
        <div className={styles.footer}><p>Meetings from {applied.start} to {applied.end} · {applied.timeZone}{applied.coachEmail ? ` · ${coaches.find(coach => coach.email === applied.coachEmail)?.name || applied.coachEmail}` : ''}</p><RecordingButton type="button" className={styles.resetButton} disabled={loading} onClick={reset}>Reset filters</RecordingButton></div>
        <div id="quality-extra-filters" hidden={!moreFilters} className={moreFilters ? styles.extraFilters : ''}>
        <label className={styles.field}>Coach<RecordingSelect ariaLabel="Coach" value={filters.coachEmail} onChange={value => setFilters({ ...filters, coachEmail: value })}
          options={[{ value: '', label: 'All coaches' }, ...coaches.map(coach => ({ value: coach.email, label: coach.name }))]} /></label>
        <label className="grid gap-1 text-xs font-semibold">From<input required type="date" className={control} value={filters.start} onChange={event => setFilters({ ...filters, start: event.target.value })} /></label>
        <label className="grid gap-1 text-xs font-semibold">To<input required type="date" min={filters.start} className={control} value={filters.end} onChange={event => setFilters({ ...filters, end: event.target.value })} /></label>
        <label className="grid gap-1 text-xs font-semibold">Review status<RecordingSelect ariaLabel="Review status" value={filters.status} onChange={value => setFilters({ ...filters, status: value })}
          options={[{ value: 'completed', label: 'Completed' }, { value: 'draft', label: 'Drafts' }, { value: '', label: 'All saved reviews' }]} /></label>
        <label className="grid gap-1 text-xs font-semibold">Saved PDF<RecordingSelect ariaLabel="Saved PDF" value={filters.pdf} onChange={value => setFilters({ ...filters, pdf: value })}
          options={[{ value: '', label: 'All reviews' }, { value: 'available', label: 'Has saved PDF' }, { value: 'missing', label: 'No saved PDF yet' }]} /></label>
        <label className="grid gap-1 text-xs font-semibold">Time zone<RecordingSelect ariaLabel="Time zone" value={filters.timeZone} onChange={value => setFilters({ ...filters, timeZone: value })}
          options={[...new Set([...CALENDAR_TIME_ZONES, filters.timeZone])].map(value => ({ value, label: value }))} /></label>
        </div>
      </form>
      </section>
      {error && <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm">{error} <RecordingButton className={`${button} ml-2`} onClick={() => setEpoch(value => value + 1)}>Retry reviews</RecordingButton></div>}
      {ticketState?.key === idsKey && ticketState.error && <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm">Quality ticket states are unavailable. {ticketState.error} <RecordingButton className={`${button} ml-2`} onClick={() => setTicketEpoch(value => value + 1)}>Retry tickets</RecordingButton></div>}
      <section aria-label="Saved quality reviews" className={styles.reviews}>
        <div className={styles.resultsHeading}><p role="status">{loading ? <LoadingSkeleton label="Loading saved reviews…" variant="text" /> : <><strong>{rows.length}</strong> reviews loaded{next !== null ? ' · More available' : ''}</>}</p><span>Meeting dates in {applied.timeZone}</span></div>
        {!loading && !error && !rows.length && <div className={styles.empty}><ClipboardCheck size={32} className="mx-auto text-primary-500" /><h2>No saved reviews match these filters</h2><p>Start a portfolio sampling review from a meeting in the coach calendar, or choose another period and status.</p></div>}
        {rows.map(row => <article key={row.id} className={styles.reviewCard}>
          <div className={styles.reviewBody}>
            <div className={styles.reviewHeading}><span className={styles.avatar} aria-hidden="true"><UsersRound size={23} /></span><div><div className={styles.nameRow}><h2>{row.learnerName}</h2><span className={`${styles.status} ${row.status === 'completed' ? styles.completed : styles.draft}`}>{row.status === 'completed' ? <CircleCheck size={14} aria-hidden="true" /> : <Clock3 size={14} aria-hidden="true" />}{row.status === 'completed' ? 'Completed' : 'Draft'}</span></div><p className={styles.reviewTitle}>{row.title}</p><p className={styles.coach}>Coach: {row.coachName}</p></div></div>
            <dl className={styles.metadata}>
              <div><CalendarDays size={17} aria-hidden="true" /><div><dt>Meeting date</dt><dd>{meetingDate(row.startsAt, applied.timeZone)}</dd></div></div>
              <div><UserRound size={17} aria-hidden="true" /><div><dt>Saved by</dt><dd>{row.reviewerName || 'Not recorded'}</dd></div></div>
              <div><FileText size={17} aria-hidden="true" /><div><dt>Form type</dt><dd>{row.formTitle || row.reviewType || suggestQualityType(row.title) || 'Previous form'}</dd></div></div>
              <div><ClipboardCheck size={17} aria-hidden="true" /><div><dt>Follow-up actions</dt><dd>{row.actionCount} · Review v{row.version}</dd></div></div>
            </dl>
            <p className={`${styles.evidence} ${row.status === 'draft' ? styles.evidencePending : ''}`}>{row.status === 'draft' ? <Clock3 size={14} aria-hidden="true" /> : <FileCheck2 size={14} aria-hidden="true" />}{row.pdfVersion ? `PDF saved · v${row.pdfVersion}` : row.status === 'completed' ? 'Completed · PDF can be prepared' : 'Draft · Continue the review to complete it'}</p>
            {(row.status === 'completed' || tickets?.[row.id]) && <p className={styles.ticket}>Quality ticket: {!tickets ? ticketState?.error ? 'Unavailable' : 'Loading…' : ticketSummary(tickets[row.id])}</p>}
          </div>
          <div className={styles.reviewActions}>{tickets?.[row.id] && <RecordingButton type="button" className={button} onClick={() => { setTicketDirty(false); setSelectedTicket(row.id); }}>Manage ticket</RecordingButton>}{(row.pdfVersion || row.status === 'completed') && <QualityPdfActions key={`${row.id}:${row.status === 'completed' ? row.version : row.pdfVersion}`} reviewId={row.id} version={row.status === 'completed' ? row.version : row.pdfVersion!} />}<RecordingLink className={button} aria-label={`Open review for ${row.learnerName}`} to={{ search: writeLocation(applied, row.id).toString() }}>View details<ArrowRight size={15} aria-hidden="true" /></RecordingLink></div>
        </article>)}
        {next !== null && <div className={styles.loadMore}><RecordingButton className={button} disabled={loading} onClick={() => setPage({ key: listKey, offset: next })}>Load more reviews<ChevronDown size={15} aria-hidden="true" /></RecordingButton></div>}
      </section>
      {selected && <Suspense fallback={<p role="status">Opening saved review…</p>}><QualityReviewDialog key={selected} reviewId={selected} timeZone={applied.timeZone} onDirtyChange={reportDirty} onBusyChange={reportBusy}
        onClose={() => { dirty.current = false; setParams(writeLocation(applied)); }} onSaved={() => { dirty.current = false; refresh(); }} /></Suspense>}
      {selectedTicket && <QualityModal title="Quality ticket" onClose={() => { if (!ticketBusy && (!ticketDirty || window.confirm('Discard unsaved ticket changes?'))) setSelectedTicket(null); }}>
        <FeedbackTicketPanel key={selectedTicket} reviewId={selectedTicket} onDirtyChange={setTicketDirty} onBusyChange={setTicketBusy}
          onSaved={ticket => setTicketState(current => current?.key === idsKey ? { ...current, tickets: { ...current.tickets, [selectedTicket]: { ...current.tickets[selectedTicket], ...ticket } } } : current)} />
      </QualityModal>}
    </main>;
  if (embedded) return content;
  return <WorkspaceShell role="curriculum" roleLabel="Curriculum Designer" workspaceLabel="Curriculum Studio"
    pageTitle="Quality Assurance" pageSubtitle="Curriculum Studio" breadcrumbCurrentLabel="Quality Checks" navItems={curriculumNavItems}>{content}</WorkspaceShell>;
}
