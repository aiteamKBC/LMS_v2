import { Link, useLocation } from "react-router-dom";
import { QualityPageHeader } from '@/pages/quality/QualityPageHeader';
import { RecordingButton } from '@/components/feature/RecordingControls';
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { FeedbackLeaveGuard, positiveId, useFeedbackNavigation, useFeedbackOverlay, useFeedbackScroll } from "@/features/feedback/useFeedbackNavigation";
import { useFeedbackTabResource } from "@/features/feedback/useFeedbackTabResource";
import { ArrowUpRight, CircleAlert, CircleCheck, CircleMinus, Info, MessagesSquare, RefreshCw, Search, SlidersHorizontal } from "lucide-react";
import { feedbackApi, type FeedbackTicketReport, type FeedbackQualityTicket, type FeedbackResponse, type FeedbackScoreClass } from "@/api/feedback";
import { FormRenderer } from "@/features/feedback/FormRenderer";
import { qualityDashboardFeedbackTypeEntries } from "@/features/feedback/feedbackDashboardData";
import { QUALITY_TICKET_CHANGED } from "@/features/feedback/qualityTicketEvents";
import { useAuth } from "@/hooks/useAuth";
import QualityModal from "@/pages/coaching-recordings/QualityModal";
import FeedbackTicketPanel from "./FeedbackTicketPanel";
import FeedbackAssignmentCell from "./FeedbackAssignmentCell";
import LectureReviews from "./LectureReviews";
import FeedbackStatusCell from "./FeedbackStatusCell";
import styles from "./FeedbacksPage.module.css";

const classes: Record<FeedbackScoreClass, { label: string }> = {
  negative: { label: "Negative" },
  neutral: { label: "Neutral" },
  positive: { label: "Positive" },
  unscored: { label: "Unscored" },
};
const metrics = [
  { kind: null, label: "Total responses", icon: MessagesSquare, description: "All submitted feedback" },
  { kind: "negative", label: "Negative", icon: CircleAlert, description: "Feedback needing urgent attention" },
  { kind: "neutral", label: "Neutral", icon: CircleMinus, description: "Feedback to review and follow up" },
  { kind: "positive", label: "Positive", icon: CircleCheck, description: "Positive feedback from respondents" },
] as const;
type TicketScope = "all" | "open" | "closed" | "none";
const RESPONSE_PAGE_SIZE = 50;
const feedbackDate = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "Europe/London" });
const ticketScope = (ticket: FeedbackQualityTicket | undefined): Exclude<TicketScope, "all"> =>
  !ticket ? "none" : ["closed", "resolved"].includes(ticket.status.toLowerCase()) ? "closed" : "open";
const dateLabel = (value: string | null) => value
  ? feedbackDate.format(new Date(value))
  : "Not recorded";

export default function FeedbacksPage() {
  const { auth } = useAuth();
  const accountId = auth.account?.id ?? null;
  return <FeedbackList key={accountId} accountId={accountId} />;
}

function FeedbackList({ accountId }: { accountId: number | null }) {
  const { params: searchParams, change, open, privateFilters, remember } = useFeedbackNavigation();
  const { state } = useLocation();
  const requested = searchParams.get("classification");
  const classification = requested === "review" ? "review" : requested && Object.prototype.hasOwnProperty.call(classes, requested) ? requested as FeedbackScoreClass : null;
  const formType = searchParams.get("type") || "all";
  const formId = positiveId(searchParams.get("formId"));
  const groupId = searchParams.get("group") || "";
  const from = searchParams.get("from") || "";
  const to = searchParams.get("to") || "";
  const search = privateFilters.ticketSearch || "";
  const scope: TicketScope = (["open", "closed", "none"] as const).find(value => value === searchParams.get("scope")) ?? "all";
  const notes = searchParams.get("notes") || "all";
  const assigned = privateFilters.assigned || "all";
  const showFilters = searchParams.get("filters") === "1";
  const sortNewest = searchParams.get("sort") !== "oldest";
  const reviewing = accountId !== null && searchParams.get("lecturers") === "review";
  const selectedId = accountId === null || reviewing ? null : positiveId(searchParams.get("response"));
  const showingList = !reviewing && selectedId === null;
  const [listMounted, setListMounted] = useState(showingList);
  useEffect(() => { if (showingList) setListMounted(true); }, [showingList]);
  const [retry, setRetry] = useState(0);
  const [ticketRetry, setTicketRetry] = useState(0);
  const [pagination, setPagination] = useState<{ key: string; page: number } | null>(null);
  const [catalog, setCatalog] = useState<{ accountId: number; forms: NonNullable<FeedbackTicketReport["forms"]>; groups: FeedbackTicketReport["groups"] } | null>(null);
  const [ticketResult, setTicketResult] = useState<{ key: string; tickets?: Record<string, FeedbackQualityTicket>; automationReady?: boolean | null; error?: string } | null>(null);
  const [detail, setDetail] = useState<FeedbackResponse | null>(null);
  const [detailError, setDetailError] = useState("");
  const [detailRetry, setDetailRetry] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const ticketRevision = useRef(0);
  const ticketCache = useRef<{
    key: string; checked: number; ids: Set<number>; tickets: Record<string, FeedbackQualityTicket>;
    automationReady: boolean | null; retry: number;
  } | null>(null);
  const filters = { includeForms: true, classificationsOnly: true as const, ...(formType !== "all" ? { formType } : {}),
    ...(formId ? { formId: Number(formId) } : {}), ...(groupId ? { groupId } : {}),
    ...(from ? { submittedFrom: from } : {}), ...(to ? { submittedTo: to } : {}) };
  const key = JSON.stringify([accountId, filters, retry]);
  const loadReport = useCallback(async () => {
    const [, request] = JSON.parse(key) as [number, typeof filters, number];
    const { analytics } = await (retry ? feedbackApi.insightsDashboard(request, true) : feedbackApi.insightsDashboard(request));
    if (!analytics.insights?.classification) throw new Error("Feedback classifications are unavailable.");
    return analytics;
  }, [key, retry]);
  const { data: report, error } = useFeedbackTabResource(loadReport, listMounted && accountId !== null, retry, key);
  const scroll = useFeedbackScroll<HTMLDivElement>("quality-feedback", Boolean(report));
  const tickets = ticketResult?.key === key ? ticketResult.tickets : undefined;
  const ticketError = ticketResult?.key === key ? ticketResult.error : undefined;
  useEffect(() => {
    if (report && accountId !== null) setCatalog({ accountId, forms: report.forms ?? [], groups: report.groups });
  }, [accountId, report]);

  useEffect(() => {
    if (!report) return;
    const ids = report.insights.classification.responses
      .filter(row => !classification || (classification === "review"
        ? row.classification === "negative" || row.classification === "neutral" : row.classification === classification))
      .map(row => row.responseId);
    const cached = ticketCache.current;
    const reuse = cached?.key === key && cached.retry === ticketRetry && Date.now() - cached.checked < 30000;
    const needed = reuse ? ids.filter(id => !cached.ids.has(id)) : ids;
    if (!needed.length) {
      setTicketResult({ key, tickets: reuse ? cached.tickets : {}, automationReady: reuse ? cached.automationReady : null });
      return;
    }
    if (reuse) setTicketResult(null);
    let active = true;
    const revision = ++ticketRevision.current;
    void feedbackApi.qualityTickets(needed).then(value => {
      if (!active || revision !== ticketRevision.current) return;
      const tickets = reuse ? { ...cached.tickets, ...value.tickets } : value.tickets;
      const automationReady = value.automationReady;
      ticketCache.current = {
        key, retry: ticketRetry, ids: new Set(reuse ? [...cached.ids, ...needed] : ids),
        tickets, automationReady, checked: reuse ? cached.checked : Date.now(),
      };
      setTicketResult({ key, tickets, automationReady });
    }).catch(reason => {
      if (!active || revision !== ticketRevision.current) return;
      ticketCache.current = null;
      setTicketResult({ key, error: reason instanceof Error ? reason.message : "Ticket states are unavailable." });
    });
    return () => { active = false; };
  }, [report, key, ticketRetry, classification]);

  useEffect(() => {
    const refresh = () => setTicketRetry(value => value + 1);
    const changed = (event: Event) => {
      const detail = (event as CustomEvent<{ responseId: number; status: string; updatedLocally?: boolean }>).detail;
      if (detail?.updatedLocally) return;
      if (!detail?.responseId) { refresh(); return; }
      const { responseId, status } = detail;
      ticketCache.current = null;
      setTicketResult(current => {
        const ticket = current?.tickets?.[responseId];
        return current && ticket ? { ...current, tickets: { ...current.tickets, [responseId]: { ...ticket, status } } } : current;
      });
    };
    window.addEventListener(QUALITY_TICKET_CHANGED, changed);
    return () => window.removeEventListener(QUALITY_TICKET_CHANGED, changed);
  }, []);

  useEffect(() => {
    if (!showingList) return;
    const refresh = () => setTicketRetry(value => value + 1);
    const onFocus = () => { if (Date.now() - (ticketCache.current?.checked ?? 0) >= 30000) refresh(); };
    if (ticketCache.current && document.visibilityState === "visible") onFocus();
    window.addEventListener("focus", onFocus);
    const interval = window.setInterval(() => { if (document.visibilityState === "visible") refresh(); }, 30000);
    return () => { window.removeEventListener("focus", onFocus); window.clearInterval(interval); };
  }, [showingList]);

  useEffect(() => {
    setDirty(false); setBusy(false);
  }, [selectedId]);

  useEffect(() => {
    setDetail(null); setDetailError("");
    if (selectedId == null) return;
    let active = true;
    void feedbackApi.response(selectedId).then(({ response }) => {
      if (response.id !== selectedId) throw new Error("The requested response is unavailable.");
      if (active) setDetail(response);
    }).catch(reason => { if (active) setDetailError(reason instanceof Error ? reason.message : "Response could not be loaded."); });
    return () => { active = false; };
  }, [selectedId, detailRetry]);

  const selectClassification = (next: FeedbackScoreClass | "review" | null) => change({ classification: next });
  const reset = () => change({
    type: null, formId: null, group: null, from: null, to: null, notes: null, scope: null, classification: null,
  }, { privateFilters: { assigned: "", ticketSearch: "" } });
  const counts = report?.insights?.classification;
  const query = search.trim().toLocaleLowerCase();
  const classified = (counts?.responses ?? []).filter(row =>
    (!classification || (classification === "review" ? ["neutral", "negative"].includes(row.classification) : row.classification === classification))
    && (!query || [row.respondent, row.formTitle, row.contextTitle, row.groupName, tickets?.[row.responseId]?.publicId, tickets?.[row.responseId]?.assignedTo]
      .some(value => value?.toLocaleLowerCase().includes(query))));
  const ticketCounts = { all: classified.length, open: 0, closed: 0, none: 0 };
  if (tickets) classified.forEach(row => {
    const state = ticketScope(tickets[row.responseId]);
    if (state !== "none" || row.classification === "positive") ticketCounts[state] += 1;
  });
  const rows = classified.filter(row => {
    const ticket = tickets?.[row.responseId];
    return (scope === "all" || (tickets && ticketScope(ticket) === scope))
      && (scope !== "none" || row.classification === "positive")
      && (notes === "all" || (tickets && (notes === "with" ? Boolean(ticket?.notesCount) : !ticket?.notesCount)))
      && (assigned === "all" || (tickets && (assigned === "none" ? !ticket?.assignedTo : ticket?.assignedTo === assigned)));
  }).sort((a, b) => (sortNewest ? -1 : 1) * ((a.submittedAt ?? "").localeCompare(b.submittedAt ?? "") || a.responseId - b.responseId));
  const listKey = JSON.stringify([key, classification, query, scope, notes, assigned, sortNewest]);
  const pageCount = Math.max(1, Math.ceil(rows.length / RESPONSE_PAGE_SIZE));
  const page = Math.min(pagination?.key === listKey ? pagination.page : 1, pageCount);
  const firstRow = (page - 1) * RESPONSE_PAGE_SIZE;
  const visibleRows = rows.slice(firstRow, firstRow + RESPONSE_PAGE_SIZE);
  const changePage = (next: number) => {
    setPagination({ key: listKey, page: next });
    if (scroll.current) scroll.current.scrollTop = 0;
  };
  const ticketUrl = (id: number) => {
    const query = new URLSearchParams(searchParams);
    query.set("response", String(id));
    return { search: query.toString() };
  };
  const close = useFeedbackOverlay(!showingList, reviewing ? "lecturers" : "response");
  const closeDetail = () => { if (!busy) close(); };
  const saveTicket = (responseId: number, ticket: FeedbackQualityTicket) => {
    ticketRevision.current += 1;
    const cached = ticketCache.current;
    if (cached?.key === key) cached.tickets = { ...cached.tickets, [responseId]: ticket };
    setTicketResult(current => current?.key === key && current.tickets
      ? { ...current, tickets: { ...current.tickets, [responseId]: ticket } } : current);
    window.dispatchEvent(new CustomEvent(QUALITY_TICKET_CHANGED, { detail: { responseId, status: ticket.status, updatedLocally: true } }));
  };
  const label = (text: string, control: ReactNode) => <label>{text}{control}</label>;
  const allForms = catalog?.accountId === accountId ? catalog.forms : [];
  const groups = catalog?.accountId === accountId ? catalog.groups : [];

  return <section aria-label="Quality feedback" className={styles.page}>
    {listMounted && <>
    <QualityPageHeader title="Feedbacks" description="Review submitted feedback and manage its linked Quality tickets." />
    <section aria-label="Feedback filters" className={styles.controls}>
      <div className={styles.filterToolbar}>
        {accountId !== null && <RecordingButton className={styles.button} type="button" onClick={() => open({ lecturers: "review" })}>Review lecturers</RecordingButton>}
        <div className={styles.filterHeading}><span aria-hidden="true"><SlidersHorizontal size={23} /></span><div><h2>Explore feedback</h2><p>Find responses and follow up on Quality tickets.</p></div></div>
        <RecordingButton className={styles.button} type="button" onClick={() => { setRetry(value => value + 1); setTicketRetry(value => value + 1); }}><RefreshCw size={16} aria-hidden="true" />Refresh feedback</RecordingButton>
      </div>
      <div className={styles.toolbar}>
        <label className={styles.search}><span className="sr-only">Search feedback</span><Search size={18} aria-hidden="true" /><input type="search" value={search} onChange={event => remember({ ticketSearch: event.target.value })} placeholder="Search respondent, form, session, group, ticket or assigned staff…" /></label>
        <RecordingButton className={styles.button} type="button" aria-expanded={showFilters} aria-controls="feedback-filters" onClick={() => change({ filters: showFilters ? null : 1 }, { replace: true })}><SlidersHorizontal size={16} aria-hidden="true" />Filters</RecordingButton>
        <RecordingButton className={styles.button} type="button" onClick={reset}>Clear filters</RecordingButton>
      </div>
      <div className={styles.tabs}>{([["all", "All responses"], ["open", "Open tickets"], ["closed", "Closed tickets"], ["none", "Without a ticket"]] as const).map(([value, text]) =>
        <RecordingButton key={value} type="button" className={styles.tab} aria-pressed={scope === value} disabled={value !== "all" && !tickets} onClick={() => change({ scope: value === "all" ? null : value })}>{text} <span>{value === "all" || tickets ? ticketCounts[value] : "—"}</span></RecordingButton>)}</div>
      <div className={styles.classifications}><span>Feedback classification</span>
        <RecordingButton className={styles.chip} type="button" aria-pressed={!classification && scope === "all"} onClick={() => change({ scope: null, classification: null })}>All <small>{counts?.total ?? "—"}</small></RecordingButton>
        {Object.entries(classes).filter(([value]) => value !== "unscored").map(([value, item]) => <RecordingButton key={value} type="button" className={styles.chip} aria-pressed={classification === value} onClick={() => selectClassification(value as FeedbackScoreClass)}>{item.label} <small>{counts?.[value as FeedbackScoreClass] ?? "—"}</small></RecordingButton>)}
        <RecordingButton className={styles.chip} type="button" aria-pressed={classification === "review"} onClick={() => selectClassification("review")}>Needs review <small>{counts ? counts.neutral + counts.negative : "—"}</small></RecordingButton>
      </div>
      {showFilters && <div id="feedback-filters" className={styles.filters}>
        {label("Feedback type", <select aria-label="Quality feedback type" value={formType} onChange={event => change({ type: event.target.value, formId: null, group: null })}><option value="all">All feedback types</option>{qualityDashboardFeedbackTypeEntries(allForms).map(([value, text]) => <option key={value} value={value}>{text}</option>)}</select>)}
        {label("Feedback form", <select aria-label="Quality feedback form" value={formId ?? ""} onChange={event => change({ formId: event.target.value })}><option value="">All forms</option>{allForms.filter(form => formType === "all" || form.formType === formType).map(form => <option key={form.id} value={form.id}>{form.title}</option>)}</select>)}
        {label("Group", <select aria-label="Feedback group" value={groupId} onChange={event => change({ group: event.target.value })}><option value="">All groups</option>{groups.map(group => <option key={group.id} value={group.id}>{group.name}</option>)}</select>)}
        {label("Submitted from (UK)", <input aria-label="Submitted from (UK)" type="date" value={from} max={to || undefined} onChange={event => change({ from: event.target.value })} />)}
        {label("Submitted to (UK)", <input aria-label="Submitted to (UK)" type="date" value={to} min={from || undefined} onChange={event => change({ to: event.target.value })} />)}
        {label("Assigned staff", <select aria-label="Filter assigned staff" value={assigned} disabled={!tickets} onChange={event => remember({ assigned: event.target.value })}><option value="all">All staff</option><option value="none">Unassigned</option>{[...new Set(Object.values(tickets ?? {}).map(ticket => ticket.assignedTo).filter(Boolean))].sort().map(name => <option key={name} value={name}>{name}</option>)}</select>)}
        {label("Internal notes", <select aria-label="Filter internal notes" value={notes} disabled={!tickets} onChange={event => change({ notes: event.target.value })}><option value="all">All responses</option><option value="with">Has internal notes</option><option value="without">No internal notes</option></select>)}
      </div>}
      <p className={styles.guide}><Info size={18} aria-hidden="true" /><span>Negative and neutral feedback needs review. Select a card to filter responses, or open a response to manage its Quality ticket.</span></p>
    </section>
    {report && <section aria-label="Feedback summary" className={styles.metrics}>{metrics.map(({ kind, label: title, icon: Icon, description }) => {
        const value = kind === null ? counts!.total : counts![kind];
        return <RecordingButton variant="surface" key={title} className={styles.metric} type="button" data-classification={kind ?? "all"}
          aria-label={(kind ? "Show " + kind + " responses" : "Show all responses") + " (" + value + ")"}
          aria-pressed={classification === kind} onClick={() => selectClassification(kind)}>
          <span className={styles.metricIcon}><Icon size={23} aria-hidden="true" /></span>
          <span className={styles.metricCopy}><span className={styles.metricTitle}>{title}</span><strong>{value}</strong><span className={styles.metricDescription}>{description}</span></span>
          <ArrowUpRight className={styles.metricArrow} size={18} aria-hidden="true" />
        </RecordingButton>;
      })}</section>}
    {error && <div role="alert" className={styles.error}>{error}</div>}
    {tickets && ticketResult?.automationReady === false && <p role="status" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
      Automatic Quality ticket creation is awaiting database setup. Existing ticket states and filters are available.
    </p>}
    {ticketError && <div role="alert" className={styles.error}>{ticketError} Ticket filters are unavailable; feedback responses remain visible. <RecordingButton className={styles.button} type="button" onClick={() => setTicketRetry(value => value + 1)}>Retry tickets</RecordingButton></div>}
    {!report && !error && <p role="status" className={styles.empty}>Loading feedback…</p>}
    {report && <>
      {!tickets && !ticketError && <p role="status" className="text-xs text-foreground-500">Loading linked ticket states…</p>}
      <section aria-labelledby="feedback-responses-heading" className={styles.panel}>
        <div className={styles.panelHeading}><div><h2 id="feedback-responses-heading">Feedback responses</h2><p>Review scores, assignments and linked Quality tickets.</p></div><span className={styles.resultCount}>{rows.length} responses</span></div>
      <div ref={scroll} role="region" aria-label="Feedback responses table" tabIndex={0} className={styles.tableWrap}>
        <table className={styles.table}><thead><tr><th scope="col">Respondent</th><th scope="col">Form / session</th><th scope="col">Score</th><th scope="col">Classification</th><th scope="col" aria-sort={sortNewest ? "descending" : "ascending"}><RecordingButton type="button" onClick={() => change({ sort: sortNewest ? "oldest" : null })}>Submitted {sortNewest ? "↓" : "↑"}</RecordingButton></th><th scope="col">Quality ticket</th><th scope="col">Assigned</th><th scope="col">Internal notes</th><th scope="col">View</th></tr></thead>
          <tbody>{visibleRows.map(row => {
            const ticket = tickets?.[row.responseId];
            return <tr key={row.responseId}><td>{row.respondent || "Anonymous respondent"}</td><td><strong>{row.contextTitle || row.formTitle}</strong><small>{row.formTitle} · v{row.version}</small></td><td>{row.score == null ? "—" : row.score + "%"}</td>
              <td><span className={styles.badge} data-classification={row.classification}>{classes[row.classification].label}</span></td><td>{dateLabel(row.submittedAt)}</td>
              <td>{!tickets ? ticketError ? "Unavailable" : "Loading…" : ticket ? <FeedbackStatusCell key={String(accountId) + ":" + row.responseId} responseId={row.responseId} ticket={ticket}
                ticketLink={<Link className="underline underline-offset-2" to={ticketUrl(row.responseId)}
                  state={{ ...state, feedbackOverlay: true }}>{ticket.publicId}</Link>}
                onSaved={saved => saveTicket(row.responseId, saved)} /> : "No ticket"}</td>
              <td><FeedbackAssignmentCell key={String(accountId) + ":" + row.responseId} responseId={row.responseId} ticket={ticket} available={Boolean(tickets)} onSaved={saved => saveTicket(row.responseId, saved)} /></td><td>{tickets ? ticket?.notesCount ?? 0 : "—"}</td><td><RecordingButton type="button" className={styles.view} aria-label={"View feedback response " + row.responseId} onClick={() => { if (accountId !== null) open({ response: row.responseId }); }}>View</RecordingButton></td></tr>;
          })}</tbody></table>
        {!rows.length && <p className={styles.empty}>{scope !== "all" && !tickets ? "Ticket states are unavailable. Retry tickets or clear filters." : "No responses match these filters."}</p>}
      </div>
      <footer className={styles.footer}>
        <span>{rows.length} matching responses · Open tickets includes active statuses; closed includes resolved.{scope === "none" ? " Without a ticket shows Positive feedback only." : ""}</span>
        {pageCount > 1 && <nav aria-label="Feedback response pages" className="flex items-center gap-3">
          <RecordingButton type="button" className={styles.button} onClick={() => changePage(page - 1)} disabled={page === 1}>Previous</RecordingButton>
          <span>Page {page} of {pageCount}</span>
          <RecordingButton type="button" className={styles.button} onClick={() => changePage(page + 1)} disabled={page === pageCount}>Next</RecordingButton>
        </nav>}
      </footer>
      </section>
    </>}
    </>}
    {reviewing && <LectureReviews key={accountId} onClose={close} />}
    {(dirty || busy) && <FeedbackLeaveGuard busy={busy} message="Discard unsaved ticket changes and close this response?" />}
    {selectedId != null && <QualityModal title="Feedback response" onClose={closeDetail}>
      <div className="space-y-6">
        <FeedbackTicketPanel key={String(accountId) + ":" + selectedId} responseId={selectedId} onSaved={saved => saveTicket(selectedId, saved)} onDirtyChange={setDirty} onBusyChange={setBusy} />
        <section aria-label="Feedback answers"><h3 className="mb-3 text-sm font-bold text-foreground-950">Original feedback answers</h3>
          {detailError ? <p role="alert" className={styles.error}>{detailError} <RecordingButton type="button" onClick={() => setDetailRetry(value => value + 1)}>Retry answers</RecordingButton></p> : detail?.id === selectedId ?
            <><p className="mb-4 text-xs text-foreground-500">{detail.formTitle} · {dateLabel(detail.submittedAt)}</p><FormRenderer sections={detail.sections || []} answers={Object.fromEntries((detail.sections || []).flatMap(section => section.questions.map(question => [String(question.id), question.answer ?? null])))} readOnly /></>
            : <p role="status">Loading answers…</p>}
        </section>
      </div>
    </QualityModal>}
  </section>;
}
