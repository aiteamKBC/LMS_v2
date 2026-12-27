import { Link, useInRouterContext } from 'react-router-dom';
import { positiveId, useFeedbackNavigation, useFeedbackScroll } from './useFeedbackNavigation';
import { WorkspaceHeroBanner } from '@/components/feature/WorkspaceHeroBanner';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { BarChart3, CalendarDays, ChevronRight, ClipboardList, GraduationCap, Info, Lightbulb, SlidersHorizontal, ThumbsUp, TrendingUp, TriangleAlert, Users } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, Pie, PieChart, Tooltip, XAxis, YAxis } from 'recharts';
import { feedbackApi, type FeedbackDashboardFilters, type FeedbackDashboardReport, type FeedbackFormType } from '@/api/feedback';
import { Plot } from './FeedbackInsightCharts';
import { dashboardPeriod, FEEDBACK_TYPE_LABELS, negativeCategories, qualityDashboardFeedbackTypeEntries, rankedQuestions, ukCalendarDate, weeklyClassifications } from './feedbackDashboardData';
import styles from './FeedbackDashboard.module.css';
import { NEUTRAL_SCORE_MIN, POSITIVE_SCORE_MIN, SCORE_CLASSIFICATION_TEXT } from './scoreClassification';
import { QUALITY_TICKET_CHANGED } from './qualityTicketEvents';

const kinds = [
  { key: 'positive', label: 'Positive', color: '#179b59' },
  { key: 'negative', label: 'Negative', color: '#fb4c79' },
  { key: 'neutral', label: 'Neutral', color: '#ecad3d' },
  { key: 'unscored', label: 'Unscored', color: '#a8a3bb' },
] as const;
const dateLabel = (value: string) => new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: 'numeric', timeZone: 'Europe/London' }).format(new Date(value));
const weekLabel = (value: string) => new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', timeZone: 'UTC' }).format(new Date(`${value}T12:00:00Z`));
const tick = { fill: 'var(--kbc-muted, #8f86a4)', fontSize: 10 };
const tooltipStyle = { background: 'var(--kbc-surface, #fff)', borderColor: 'var(--kbc-border, #e9e3f5)', color: 'var(--kbc-text, #242052)' };

function SplitTooltip({ active, payload }: { active?: boolean; payload?: ReadonlyArray<{ payload?: { label?: string; value?: number; color?: string } }> }) {
  const item = payload?.[0]?.payload;
  if (!active || !item) return null;
  return <div className={styles.splitTooltip}>
    <span className={styles.splitTooltipDot} style={{ background: item.color }} />
    <div><strong>{item.label} responses</strong><span>{item.value ?? 0} selected responses</span></div>
  </div>;
}

function Panel({ title, subtitle, icon, right, children, className = '' }: { title: string; subtitle?: string; icon?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return <section aria-label={title} className={`${styles.card} ${className}`}><header className={styles.cardHeader}><div><div className={styles.title}>{icon}<h3>{title}</h3></div>{subtitle && <p className={styles.subtitle}>{subtitle}</p>}</div>{right}</header>{children}</section>;
}

function ChartLegend({ all = false }: { all?: boolean }) {
  return <ul className={styles.legend}>{kinds.slice(0, all ? 4 : 2).map(item => <li key={item.key}><i aria-hidden="true" style={{ background: item.color }} />{item.label}</li>)}</ul>;
}

function QuestionRanking({ report, kind }: { report: FeedbackDashboardReport; kind: 'positive' | 'negative' }) {
  const rows = rankedQuestions(report.questionMetrics, kind);
  return <Panel title={kind === 'positive' ? 'Top Positive Questions' : 'Top Negative Questions'} subtitle="Share of scored answers · each form version kept separate" icon={kind === 'positive' ? <ThumbsUp size={22} /> : <TriangleAlert size={22} />} className={kind === 'negative' ? styles.negative : ''}>
    {rows.length ? <ol className={styles.rankList}>{rows.map(({ question, rate, count, total }) => <li key={question.questionId}><div className={styles.rankTop}><span>{question.question}</span><strong>{Math.round(rate)}%</strong></div><p className={styles.rankMeta}>{question.formTitle} · v{question.version} · {question.category} · {count}/{total} scored answers</p><div className={styles.track}><div style={{ width: `${rate}%` }} /></div></li>)}</ol> : <p className={styles.empty}>No {kind} scored answers in this selection.</p>}
  </Panel>;
}

type ReviewProps = {
  report: FeedbackDashboardReport;
  onViewResponse: (id: number) => void;
  active: boolean;
  reviewPage?: number;
  onPage?: (page: number) => void;
};

type TicketState = { status: string; error?: string; checked: number };

export function ReviewList({ report, onViewResponse, active: enabled, reviewPage, onPage }: ReviewProps) {
  const inRouter = useInRouterContext();
  const [localPage, setLocalPage] = useState(0);
  const page = reviewPage ?? localPage;
  const setPage = onPage ?? setLocalPage;
  const expanded = page > 0;
  const flagged = useMemo(() => report.insights!.classification!.responses.filter(
    item => item.classification === 'negative' || item.classification === 'neutral',
  ), [report]);
  const pages = Math.max(1, Math.ceil(flagged.length / 5));
  const current = Math.min(page, pages);
  const visible = useMemo(() => expanded ? flagged.slice((current - 1) * 5, current * 5) : flagged.slice(0, 3),
    [expanded, current, flagged]);
  const cache = useRef(new Map<number, TicketState>());
  const [states, setStates] = useState<Record<number, TicketState>>({});
  useEffect(() => {
    if (!enabled || !visible.length) return;
    let active = true;
    let loading = false;
    const ids = visible.map(item => item.responseId);
    const snapshot = () => setStates(Object.fromEntries(ids.map(id => [id, cache.current.get(id)])));
    const store = (id: number, state: TicketState) => {
      cache.current.set(id, state);
      if (cache.current.size > 100) cache.current.delete(cache.current.keys().next().value!);
    };
    const refresh = async (force = false) => {
      if (loading) return;
      const needed = ids.filter(id => force || Date.now() - (cache.current.get(id)?.checked ?? 0) >= 30000);
      if (!needed.length) return;
      loading = true;
      const previous = needed.map(id => cache.current.get(id));
      try {
        const { tickets } = await feedbackApi.qualityTickets(needed);
        if (!active) return;
        needed.forEach((id, index) => {
          if (cache.current.get(id) !== previous[index]) return;
          store(id, { status: tickets[id]?.status ?? 'none', error: tickets[id]?.error, checked: Date.now() });
        });
      } catch (error) {
        if (!active) return;
        needed.forEach((id, index) => {
          if (cache.current.get(id) !== previous[index]) return;
          store(id, { status: previous[index]?.status ?? 'error', checked: 0,
            error: error instanceof Error ? error.message : 'Ticket states are unavailable.' });
        });
      } finally {
        loading = false;
        if (active) snapshot();
      }
    };
    const changed = (event: Event) => {
      const { responseId, status } = (event as CustomEvent<{ responseId: number; status: string }>).detail;
      store(responseId, { status, checked: Date.now() });
      if (ids.includes(responseId)) snapshot();
    };
    const focus = () => { void refresh(); };
    snapshot();
    void refresh();
    window.addEventListener(QUALITY_TICKET_CHANGED, changed);
    window.addEventListener('focus', focus);
    const timer = window.setInterval(() => { if (document.visibilityState === 'visible') void refresh(true); }, 30000);
    return () => {
      active = false;
      window.removeEventListener('focus', focus);
      window.removeEventListener(QUALITY_TICKET_CHANGED, changed);
      window.clearInterval(timer);
    };
  }, [visible, enabled]);

  return <Panel title="Action Needed — Feedback to Review"
    subtitle={`Negative below ${NEUTRAL_SCORE_MIN}% · Neutral from ${NEUTRAL_SCORE_MIN}% to below ${POSITIVE_SCORE_MIN}%`}
    icon={<TriangleAlert size={25} />} className={styles.action}
    right={<button type="button" className={styles.link} disabled={!flagged.length} onClick={() => setPage(expanded ? 0 : 1)}>
      {expanded ? 'Show latest' : `View all ${flagged.length}`} →
    </button>}>
    {visible.length ? <div className={styles.reviewRows}>{visible.map(item => {
      const state = states[item.responseId];
      const ticket = state?.status ?? 'pending';
      const status = ['pending', 'error', 'none'].includes(ticket) ? '' : ticket.toLowerCase().replace(/[-_\s]+/g, '-');
      const tone = status === 'open' ? styles.qualityOpen : status === 'closed' ? styles.qualityClosed
        : status === 'resolved' ? styles.qualityResolved : status === 'in-progress' ? styles.qualityInProgress : '';
      const ticketLabel = ticket === 'pending' ? 'Loading Quality ticket…' : ticket === 'error' ? 'Quality ticket status unavailable'
        : ticket === 'none' ? 'No Quality ticket yet' : 'Quality ticket: ' + ticket.replace(/[-_]+/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
      return <article key={item.responseId} className={styles.reviewRow} data-classification={item.classification}>
        <span className={styles.classPill}>{item.classification === 'neutral'
          ? <><SlidersHorizontal size={12} />Neutral</> : <><TriangleAlert size={12} />Negative</>}</span>
        <div><strong>{item.contextTitle || item.formTitle}</strong>
          <small>{item.formTitle} · v{item.version}{item.groupName ? ` · ${item.groupName}` : ''}</small>
          <small>{item.scoredQuestions} scored questions · {item.respondent}</small></div>
        <time dateTime={item.submittedAt || undefined}>{item.submittedAt ? dateLabel(item.submittedAt) : 'Date unavailable'}</time>
        <span className={styles.score}>{item.score == null ? '—' : `${item.score}%`}</span>
        <span className={styles.reviewActions}>
          <button type="button" className={styles.reviewButton} aria-label={`Review response ${item.responseId}`} onClick={() => onViewResponse(item.responseId)}>Review<ChevronRight size={12} /></button>
          {status && inRouter
            ? <Link className={`${styles.qualityStatus} ${tone}`} state={{ feedbackOverlay: true }}
                to={`/curriculum/quality-demo?view=feedbacks&response=${item.responseId}`}>{ticketLabel}</Link>
            : <span className={`${styles.qualityStatus} ${ticket === 'error' ? styles.qualityFailed : tone}`}>{ticketLabel}</span>}
          {state?.error && <small className={styles.qualityError}>{state.error}</small>}
        </span>
      </article>;
    })}</div> : <div className={styles.empty}>No negative or neutral responses in this selection.</div>}
    {expanded && pages > 1 && <div className={styles.pager}><button type="button" className={styles.link} disabled={current === 1} onClick={() => setPage(current - 1)}>Previous</button><span>{current} / {pages}</span><button type="button" className={styles.link} disabled={current === pages} onClick={() => setPage(current + 1)}>Next</button></div>}
  </Panel>;
}

function DashboardContent({ report, onViewResponse, active }: ReviewProps) {
  const { params, change } = useFeedbackNavigation();
  const scroll = useFeedbackScroll<HTMLDivElement>('analytics', active);
  const counts = report.insights!.classification!;
  const scored = counts.positive + counts.neutral + counts.negative;
  const pie = kinds.map(item => ({ ...item, value: counts[item.key] }));
  const comparison = counts.byType.map(item => ({ ...item, label: FEEDBACK_TYPE_LABELS[item.formType] || item.formType }));
  const trend = weeklyClassifications(counts);
  const best = [...report.insights!.categories].filter(item => item.score != null).sort((a, b) => b.score! - a.score! || b.scoredAnswers - a.scoredAnswers)[0];
  const concern = negativeCategories(report.questionMetrics)[0];
  const most = counts.byType.map(item => ({ ...item, total: item.positive + item.negative + item.neutral + item.unscored })).sort((a, b) => b.total - a.total)[0];
  const kpis = [
    { label: 'Submitted feedback', value: counts.total, icon: <ClipboardList size={23} />, note: 'Completed responses in selection', tone: '' },
    { label: 'Positive responses', value: counts.positive, icon: <ThumbsUp size={23} />, note: scored ? `${Math.round(counts.positive / scored * 100)}% of scored responses` : 'No scored responses', tone: styles.green },
    { label: 'Negative responses', value: counts.negative, icon: <TriangleAlert size={23} />, note: scored ? `${Math.round(counts.negative / scored * 100)}% of scored responses` : 'No scored responses', tone: styles.red },
    { label: 'Neutral responses', value: counts.neutral, icon: <SlidersHorizontal size={23} />, note: scored ? `${Math.round(counts.neutral / scored * 100)}% of scored responses` : 'No scored responses', tone: styles.amber },
    { label: 'Response rate', value: report.coverage.rate == null ? '—' : `${report.coverage.rate}%`, icon: <Users size={23} />, note: `All-time · ${report.coverage.submitted} / ${report.coverage.assigned ?? 'unknown'} assigned`, tone: '' },
  ];
  return <>
    <div ref={scroll} className={styles.kpis}>{kpis.map(item => <section aria-label={item.label} key={item.label} className={styles.kpi}><span className={`${styles.kpiIcon} ${item.tone}`}>{item.icon}</span><div><h3>{item.label}</h3><strong>{item.value}</strong><p>{item.note}</p></div></section>)}</div>
    <div className={styles.mainGrid}>
      <ReviewList report={report} active={active} onViewResponse={onViewResponse}
        reviewPage={positiveId(params.get('reviewPage')) ?? 0} onPage={page => change({ reviewPage: page || null })} />
      <Panel title="Feedback Response Split" right={<span className={styles.badge}>Selected feedback</span>}>
        {counts.total ? <div className={styles.split}><div className={styles.donut}><Plot label="Analytics response split" height={206}><PieChart><Pie data={pie} dataKey="value" nameKey="label" innerRadius={61} outerRadius={83} paddingAngle={1} isAnimationActive={false}>{pie.map(item => <Cell key={item.key} fill={item.color} />)}</Pie><Tooltip content={<SplitTooltip />} position={{ x: 6, y: 6 }} wrapperStyle={{ pointerEvents: 'none' }} isAnimationActive={false} /></PieChart></Plot><div className={styles.donutCenter}><strong>{counts.total}</strong><span>Submitted feedback</span></div></div><ul className={`${styles.legend} ${styles.splitLegend}`}>{pie.map(item => <li key={item.key}><i aria-hidden="true" style={{ background: item.color }} /><div><span>{item.label} responses</span><strong>{item.value} ({Math.round(item.value / counts.total * 100)}%)</strong></div></li>)}</ul></div> : <p className={styles.empty}>No submitted feedback in this selection.</p>}
      </Panel>
    </div>
    <div className={styles.charts}>
      <Panel title="Positive vs Negative by Feedback Type" subtitle="Completed responses within the current filters" icon={<BarChart3 size={21} />}>
        <div className={styles.chartLegend}><ChartLegend /></div>
        {comparison.length ? <div className={styles.chartViewport}><div style={{ minWidth: comparison.length * 95 }}><Plot label="Analytics feedback type comparison" height={235}><BarChart data={comparison} margin={{ top: 12, right: 8, left: -20, bottom: 20 }} barSize={22} accessibilityLayer><CartesianGrid vertical={false} stroke="var(--kbc-border, #eeeaf5)" /><XAxis dataKey="label" tick={{ ...tick, fontSize: 9 }} interval={0} axisLine={false} tickLine={false} tickFormatter={value => String(value).replace(' Feedback', '').replace('Live Sessions', 'Live sessions')} /><YAxis allowDecimals={false} tick={tick} axisLine={false} tickLine={false} /><Tooltip contentStyle={tooltipStyle} isAnimationActive={false} /><Bar name="Positive" dataKey="positive" fill="#179b59" radius={[3, 3, 0, 0]} isAnimationActive={false} /><Bar name="Negative" dataKey="negative" fill="#fb4c79" radius={[3, 3, 0, 0]} isAnimationActive={false} /></BarChart></Plot></div></div> : <p className={styles.empty}>No feedback type data in this selection.</p>}
        <details className={styles.details}><summary>View counts by feedback type</summary><div className={styles.tableWrap}><table><thead><tr><th>Feedback type</th>{kinds.map(item => <th key={item.key}>{item.label}</th>)}</tr></thead><tbody>{comparison.map(item => <tr key={item.formType}><td>{item.label}</td>{kinds.map(kind => <td key={kind.key}>{item[kind.key]}</td>)}</tr>)}</tbody></table></div></details>
      </Panel>
      <Panel title="Feedback Response Trend" subtitle="Weekly response counts · week starting Monday · UK time" icon={<TrendingUp size={21} />}>
        <div className={styles.chartLegend}><ChartLegend /></div>
        {trend.length ? <Plot label="Analytics weekly response trend" height={235}><LineChart data={trend} margin={{ top: 12, right: 12, left: -20, bottom: 20 }} accessibilityLayer><CartesianGrid vertical={false} stroke="var(--kbc-border, #eeeaf5)" /><XAxis dataKey="week" tickFormatter={weekLabel} tick={tick} minTickGap={25} axisLine={false} tickLine={false} /><YAxis allowDecimals={false} tick={tick} axisLine={false} tickLine={false} /><Tooltip contentStyle={tooltipStyle} labelFormatter={value => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) ? `Week of ${weekLabel(value)}` : ''} isAnimationActive={false} /><Line name="Positive" dataKey="positive" stroke="#179b59" strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} /><Line name="Negative" dataKey="negative" stroke="#fb4c79" strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} /></LineChart></Plot> : <p className={styles.empty}>No dated responses in this selection.</p>}
        <details className={styles.details}><summary>View weekly response counts</summary><div className={styles.tableWrap}><table><thead><tr><th>Week starting</th><th>Positive</th><th>Negative</th></tr></thead><tbody>{trend.map(item => <tr key={item.week}><td>{dateLabel(`${item.week}T12:00:00Z`)}</td><td>{item.positive}</td><td>{item.negative}</td></tr>)}</tbody></table></div></details>
      </Panel>
    </div>
    <div className={styles.bottom}>
      <QuestionRanking report={report} kind="positive" />
      <QuestionRanking report={report} kind="negative" />
      <Panel title="Key Insights" subtitle="Calculated from scored answers in this selection" icon={<Lightbulb size={22} />}>
        <div className={styles.keyGrid}><article className={styles.key}><GraduationCap size={24} />Highest-scoring category<strong>{best?.category || 'No scored category'}</strong>{best && <><b>{Math.round(best.score!)}%</b><small>{best.formTitle} · v{best.version}<br />{best.scoredAnswers} scored answers</small></>}</article><article className={`${styles.key} ${styles.keyNegative}`}><TriangleAlert size={24} />Highest negative answer share<strong>{concern?.label || 'No negative answers'}</strong>{concern && <><b>{Math.round(concern.rate)}%</b><small>{concern.form} · v{concern.version}<br />{concern.negative}/{concern.total} scored answers</small></>}</article><article className={`${styles.key} ${styles.keyPurple}`}><Users size={24} />Most submitted feedback<strong>{most ? FEEDBACK_TYPE_LABELS[most.formType] : 'No responses'}</strong>{most && <><b>{most.total} responses</b><small>Within the selected filters</small></>}</article></div>
      </Panel>
    </div>
    <p className={styles.note}>Classification uses question scores and importance weights: {SCORE_CLASSIFICATION_TEXT} {counts.unscored} responses have no included scored answers and remain Unscored. Text is not analysed by AI. Response rate covers all-time assignments for the selected type, group and module; date and classification filters affect the other panels only. Neutral and Unscored are shown in the split and excluded from the two-series comparison and trend.</p>
  </>;
}

export function FeedbackDashboard({ onViewResponse, active: enabled = true, revision = 0 }: { onViewResponse: (id: number) => void; active?: boolean; revision?: number }) {
  const { params, change } = useFeedbackNavigation();
  const type = params.get('type');
  const formType = type === 'all' ? 'all' : type && Object.prototype.hasOwnProperty.call(FEEDBACK_TYPE_LABELS, type)
    ? type as FeedbackFormType : 'post_lecture';
  const period = params.get('weeks');
  const weeks = period && ['0', '4', '8', '12'].includes(period) ? Number(period) : 8;
  const classification = kinds.find(item => item.key === params.get('classification'))?.key ?? 'all';
  const group = params.get('group') || '';
  const moduleId = params.get('module') || '';
  const filter = (fields: Record<string, string | null>) => change({ ...fields, reviewPage: null });
  const [today] = useState(() => ukCalendarDate(new Date()));
  const [retry, setRetry] = useState(0);
  const cache = useRef(new Map<string, { report: FeedbackDashboardReport; at: number; retry: number }>());
  const requests = useRef(new Map<string, number>());
  const [updating, setUpdating] = useState(false);
  const [result, setResult] = useState<{ key: string; report?: FeedbackDashboardReport; error?: string } | null>(null);
  const filters: FeedbackDashboardFilters = { ...(formType !== 'all' ? { formType } : {}), ...(group ? { groupId: group } : {}), ...(moduleId ? { moduleId } : {}), ...(classification !== 'all' ? { classification } : {}), ...dashboardPeriod(today, weeks) };
  const cacheKey = JSON.stringify([filters, revision]);
  const key = JSON.stringify([cacheKey, retry]);
  const report = (result?.key === key ? result.report : undefined) || cache.current.get(cacheKey)?.report;
  const error = result?.key === key ? result.error : undefined;
  const groups = report?.groups || result?.report?.groups || [];
  const modules = report?.modules || result?.report?.modules || [];
  const label = formType === 'all' ? 'All Feedback Types' : FEEDBACK_TYPE_LABELS[formType];
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    const [cacheKey, attempt] = JSON.parse(key) as [string, number];
    const previous = cache.current.get(cacheKey);
    if (previous && previous.retry === attempt && Date.now() - previous.at < 30000) {
      setResult({ key, report: previous.report });
      setUpdating(false);
      return;
    }
    setUpdating(true);
    const requestNumber = (requests.current.get(cacheKey) || 0) + 1;
    requests.current.set(cacheKey, requestNumber);
    const [request] = JSON.parse(cacheKey) as [FeedbackDashboardFilters, number];
    const read = attempt || revision ? feedbackApi.insightsDashboard(request, true) : feedbackApi.insightsDashboard(request);
    read.then(({ analytics }) => {
      if (!analytics.insights?.classification) throw new Error('Score classifications are not available in this report.');
      if (requests.current.get(cacheKey) !== requestNumber) return;
      cache.current.set(cacheKey, { report: analytics, at: Date.now(), retry: attempt });
      requests.current.delete(cacheKey);
      if (cache.current.size > 10) cache.current.delete(cache.current.keys().next().value!);
      if (active) { setResult({ key, report: analytics }); setUpdating(false); }
    }).catch(error => {
      if (active) {
        const status = error && typeof error === 'object' && 'status' in error ? Number(error.status) : 0;
        if (status === 401 || status === 403) { cache.current.clear(); requests.current.clear(); }
        setResult({ key, report: cache.current.get(cacheKey)?.report, error: error instanceof Error ? error.message : 'Could not load analytics.' });
        setUpdating(false);
      }
    });
    return () => { active = false; };
  }, [key, enabled, revision]);
  useEffect(() => {
    if (!enabled) return;
    const refresh = () => {
      if (Date.now() - (cache.current.get(cacheKey)?.at ?? 0) >= 30000) setRetry(value => value + 1);
    };
    window.addEventListener('focus', refresh);
    return () => window.removeEventListener('focus', refresh);
  }, [enabled, cacheKey]);
  return <section aria-label="Analytics dashboard" className={styles.root}>
    <WorkspaceHeroBanner title="Analytics" description="Monitor positive, neutral and negative feedback, response trends and questions that need your attention." icon="ri-bar-chart-box-line" />
    <div className={styles.filters}><div className={styles.filterFields}>
      <div className={styles.filter}><ClipboardList className={styles.filterIcon} size={34} /><label>Feedback type filter<select aria-label="Analytics feedback type" value={formType} onChange={event => filter({ type: event.target.value, group: null, module: null })}><option value="all">All Feedback Types</option>{qualityDashboardFeedbackTypeEntries().map(([value, text]) => <option key={value} value={value}>{text}</option>)}</select></label></div>
      <div className={styles.filter}><CalendarDays className={styles.filterIcon} size={34} /><label>Date range<select aria-label="Analytics date range" value={weeks} onChange={event => filter({ weeks: event.target.value })}><option value={4}>Last 4 weeks</option><option value={8}>Last 8 weeks</option><option value={12}>Last 12 weeks</option><option value={0}>All time</option></select></label></div>
      <div className={styles.filter}><SlidersHorizontal className={styles.filterIcon} size={34} /><label>Classification<select aria-label="Analytics classification" value={classification} onChange={event => filter({ classification: event.target.value })}><option value="all">All classifications</option>{kinds.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label></div>
      <div className={styles.filter}><Users className={styles.filterIcon} size={34} /><label>Learner group<select aria-label="Analytics learner group" value={group} disabled={!report} onChange={event => filter({ group: event.target.value, module: null })}><option value="">All groups</option>{groups.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label></div>
      <div className={styles.filter}><GraduationCap className={styles.filterIcon} size={34} /><label>Module<select aria-label="Analytics module" value={moduleId} disabled={!report || (!modules.length && !moduleId)} onChange={event => filter({ module: event.target.value })}><option value="">All modules</option>{modules.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}{moduleId && !modules.some(item => item.id === moduleId) && <option value={moduleId}>Selected module (not in current list)</option>}</select></label></div>
    </div><aside className={styles.scope}><Info size={21} /><div><strong>Showing data for {label}</strong>All panels follow this selection. Group and module use the values saved with the lecture or form.</div></aside></div>
    <div><button type="button" className={styles.link} disabled={updating} onClick={() => setRetry(value => value + 1)}>Refresh analytics</button>{report && updating && <span role="status" className={styles.subtitle}> Updating analytics…</span>}</div>
    {error && <div role="alert" className={styles.error}>{report && 'Could not refresh analytics. Showing the previous report. '}{error} <button type="button" className={styles.link} onClick={() => setRetry(value => value + 1)}>Retry analytics</button></div>}
    {report ? <DashboardContent report={report} active={enabled} onViewResponse={onViewResponse} /> : !error && <div role="status" className={styles.loading}>Loading analytics…</div>}
  </section>;
}
