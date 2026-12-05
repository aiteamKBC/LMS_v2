import { memo, useDeferredValue, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { coachEffectivenessReviews, invalidateQualityReviews, qualityReviewTickets, qualityTicketBucket, type CoachEffectivenessReview, type QualityReviewTicket } from '@/api/coachingQualityReviews';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { BUSINESS_TIME_ZONE } from '@/lib/timeZones';
import { curriculumNavItems } from '@/mocks/navigation';
import FeedbackTicketPanel from '@/pages/dashboard/components/FeedbackTicketPanel';
import QualityModal from '@/pages/coaching-recordings/QualityModal';
import { businessMonth, coachEffectiveness, improvementTrend, ratingsReport, type MeetingTrend } from './model';

const chartColours = { red: '#dc3545', amber: '#e99620', green: '#16a34a', resolved: '#15965a', improving: '#4b8fe8', repeated: '#e99620', worsened: '#dc3545' };
const criteriaPageSize = 10;
const ticketPageSize = 10;
const tooltipStyle = { borderRadius: 10, border: '1px solid #e3d9eb', background: '#fff', color: '#241530', fontSize: 12 };
const meetingDate = (instant: string) => new Intl.DateTimeFormat('en-GB', {
  timeZone: BUSINESS_TIME_ZONE, day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
}).format(new Date(instant));
const monthLabel = (month: string) => new Intl.DateTimeFormat('en-GB', {
  timeZone: BUSINESS_TIME_ZONE, month: 'short', year: 'numeric',
}).format(new Date(`${month}-01T12:00:00Z`));
const percentage = (part: number, total: number) => `${total ? (part / total * 100).toFixed(1) : '0.0'}%`;

const MeetingRatingsChart = memo(function MeetingRatingsChart({ meetings, ratingFilter }: {
  meetings: MeetingTrend[]; ratingFilter: 'red' | 'amber' | null;
}) {
  return <ResponsiveContainer width="100%" height="100%"><BarChart data={meetings} margin={{ top: 8, right: 16, left: 0, bottom: 24 }}>
    <CartesianGrid strokeDasharray="3 3" vertical={false} />
    <XAxis dataKey="startsAt" tickFormatter={(value: string) => meetingDate(value).split(',')[0]} angle={-35} textAnchor="end" height={60} fontSize={10} />
    <YAxis allowDecimals={false} fontSize={11} />
    <Tooltip contentStyle={tooltipStyle} labelFormatter={(_, payload) => {
      const meeting = payload?.[0]?.payload as MeetingTrend | undefined;
      return meeting ? `${meeting.coachName} · ${meetingDate(meeting.startsAt)}` : '';
    }} />
    {(!ratingFilter || ratingFilter === 'red') && <Bar dataKey="red" name="Red" stackId="rag" fill={chartColours.red} isAnimationActive={false} />}
    {(!ratingFilter || ratingFilter === 'amber') && <Bar dataKey="amber" name="Amber" stackId="rag" fill={chartColours.amber} isAnimationActive={false} />}
    {!ratingFilter && <Bar dataKey="green" name="Green" stackId="rag" fill={chartColours.green} isAnimationActive={false} />}
  </BarChart></ResponsiveContainer>;
});

type Movement = { name: string; value: number; fill: string };
const MovementChart = memo(function MovementChart({ transitions }: { transitions: Movement[] }) {
  return <ResponsiveContainer width="100%" height="100%"><BarChart data={transitions} layout="vertical" margin={{ left: 4, right: 20 }}>
    <CartesianGrid strokeDasharray="3 3" horizontal={false} />
    <XAxis type="number" allowDecimals={false} />
    <YAxis type="category" dataKey="name" width={80} fontSize={11} />
    <Tooltip contentStyle={tooltipStyle} />
    <Bar dataKey="value" name="Criteria" radius={[0, 4, 4, 0]} isAnimationActive={false}>{transitions.map((item) => <Cell key={item.name} fill={item.fill} />)}</Bar>
  </BarChart></ResponsiveContainer>;
});

type PerformancePoint = ReturnType<typeof improvementTrend>[number];
const PerformanceChart = memo(function PerformanceChart({ points }: { points: PerformancePoint[] }) {
  return <ResponsiveContainer width="100%" height="100%"><LineChart data={points} margin={{ top: 12, right: 24, left: 0, bottom: 24 }}>
    <CartesianGrid strokeDasharray="3 3" vertical={false} />
    <XAxis dataKey="month" tickFormatter={monthLabel} angle={-35} textAnchor="end" height={60} fontSize={10} />
    <YAxis domain={[0, 100]} tickFormatter={(value: number) => `${value}%`} fontSize={11} />
    <Tooltip contentStyle={tooltipStyle} labelFormatter={(_, payload) => {
      const point = payload?.[0]?.payload as PerformancePoint | undefined;
      return point ? `${monthLabel(point.month)} · ${point.improved} improved, ${point.declined} declined of ${point.compared} compared` : '';
    }} />
    <Line type="linear" dataKey="performance" name="Improved criteria" unit="%" stroke="#6b2ca0" strokeWidth={3} dot={{ r: 4 }} activeDot={{ r: 6 }} isAnimationActive={false} />
    <Line type="linear" dataKey="declination" name="Declined criteria" unit="%" stroke="#dc3545" strokeWidth={3} dot={{ r: 4 }} activeDot={{ r: 6 }} isAnimationActive={false} />
  </LineChart></ResponsiveContainer>;
});

export default function CoachEffectivenessPage() {
  return <WorkspaceShell role="curriculum" roleLabel="Curriculum Designer" navItems={curriculumNavItems}
    workspaceLabel="Curriculum Studio" pageTitle="Coach Effectiveness" pageSubtitle="Coach quality outcomes"
    breadcrumbCurrentLabel="Coach Effectiveness">
    <CoachEffectivenessContent />
  </WorkspaceShell>;
}

function CoachEffectivenessContent() {
  const [reviews, setReviews] = useState<CoachEffectivenessReview[]>([]);
  // The controls show each choice immediately; the heavy analysis and charts follow
  // the deferred copies, so a click is never blocked by recalculating every review.
  const [coachChoice, setCoachEmail] = useState('');
  const [formChoice, setFormKey] = useState('');
  const [criterionChoice, setCriterionKey] = useState('');
  const [monthChoice, setMonthKey] = useState('');
  const [ratingChoice, setRatingFilter] = useState<'red' | 'amber' | null>(null);
  const coachEmail = useDeferredValue(coachChoice);
  const formKey = useDeferredValue(formChoice);
  const criterionKey = useDeferredValue(criterionChoice);
  const monthKey = useDeferredValue(monthChoice);
  const ratingFilter = useDeferredValue(ratingChoice);
  const updating = coachChoice !== coachEmail || formChoice !== formKey || criterionChoice !== criterionKey
    || monthChoice !== monthKey || ratingChoice !== ratingFilter;
  const [showRecurringReport, setShowRecurringReport] = useState(false);
  const [criteriaPage, setCriteriaPage] = useState(1);
  const [ticketPage, setTicketPage] = useState(1);
  const [ticketState, setTicketState] = useState<{ key: string; tickets: Record<string, QualityReviewTicket> | null; error: string } | null>(null);
  const [selectedTicket, setSelectedTicket] = useState<string | null>(null);
  const [ticketDirty, setTicketDirty] = useState(false);
  const [ticketBusy, setTicketBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState('');
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    void coachEffectivenessReviews(controller.signal)
      .then((value) => { if (!controller.signal.aborted) setReviews(value); })
      .catch((reason) => { if (!controller.signal.aborted) { setReviews([]); setError(reason instanceof SyntaxError ? 'Coach quality data is unavailable. The server returned an invalid response; please retry.' : reason instanceof Error ? reason.message : 'Coach quality reviews could not be loaded.'); } })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [retry]);

  const coaches = useMemo(() => [...new Map(reviews.map((review) => [review.coachEmail.toLowerCase(),
    { email: review.coachEmail.toLowerCase(), name: review.coachName || review.coachEmail }])).values()]
    .sort((left, right) => left.name.localeCompare(right.name)), [reviews]);
  const selectedCoach = coaches.some((coach) => coach.email === coachEmail) ? coachEmail : '';
  const coachReviews = useMemo(() => reviews.filter((review) => !selectedCoach || review.coachEmail.toLowerCase() === selectedCoach), [reviews, selectedCoach]);
  const forms = useMemo(() => [...new Map(coachReviews.map((review) => [review.formKey,
    { key: review.formKey, title: review.formTitle }])).values()]
    .sort((left, right) => left.title.localeCompare(right.title)), [coachReviews]);
  const selectedForm = forms.some((form) => form.key === formKey) ? formKey : '';
  const formReviews = useMemo(() => coachReviews.filter((review) => !selectedForm || review.formKey === selectedForm), [coachReviews, selectedForm]);
  const criteria = useMemo(() => [...new Map(formReviews.flatMap((review) => review.criteria.map((criterion) => {
    const key = `${review.formKey}\u0000${criterion.id}`;
    return [key, { key, label: criterion.label, formTitle: review.formTitle }] as const;
  }))).values()].sort((left, right) => left.label.localeCompare(right.label) || left.formTitle.localeCompare(right.formTitle)), [formReviews]);
  const selectedCriterion = criteria.some((criterion) => criterion.key === criterionKey) ? criterionKey : '';
  const filteredReviews = useMemo(() => formReviews.flatMap((review) => {
    if (!selectedCriterion) return [review];
    const criteria = review.criteria.filter((criterion) => `${review.formKey}\u0000${criterion.id}` === selectedCriterion);
    return criteria.length ? [{ ...review, criteria }] : [];
  }), [formReviews, selectedCriterion]);
  const months = useMemo(() => [...new Set(filteredReviews.map((review) => businessMonth(review.startsAt)))].sort().reverse(), [filteredReviews]);
  const selectedMonth = months.includes(monthKey) ? monthKey : '';
  const monthlyReviews = useMemo(() => filteredReviews.filter((review) => !selectedMonth || businessMonth(review.startsAt) === selectedMonth), [filteredReviews, selectedMonth]);
  const allMeetingsByCoach = useMemo(() => {
    const meetings = new Map<string, Set<string>>();
    for (const review of reviews) {
      if (selectedMonth && businessMonth(review.startsAt) !== selectedMonth) continue;
      const coach = review.coachEmail.toLowerCase();
      const coachMeetings = meetings.get(coach) ?? new Set<string>();
      coachMeetings.add(review.meetingKey);
      meetings.set(coach, coachMeetings);
    }
    return meetings;
  }, [reviews, selectedMonth]);
  const analysis = useMemo(() => coachEffectiveness(filteredReviews, '', selectedMonth), [filteredReviews, selectedMonth]);
  const performanceCoach = selectedCoach || (coaches.length === 1 ? coaches[0].email : '');
  const movement = ratingFilter ? analysis.transitionsByOrigin[ratingFilter] : analysis;
  const recurringCriteria = useMemo(() => ratingFilter
    ? analysis.recurringCriteria.filter((item) => item[ratingFilter === 'red' ? 'redOccurrences' : 'amberOccurrences'] > 0)
    : analysis.recurringCriteria, [analysis, ratingFilter]);
  const criteriaPageCount = Math.ceil(recurringCriteria.length / criteriaPageSize);
  const currentCriteriaPage = Math.min(criteriaPage, Math.max(1, criteriaPageCount));
  const criteriaStart = (currentCriteriaPage - 1) * criteriaPageSize;
  const visibleCriteria = recurringCriteria.slice(criteriaStart, criteriaStart + criteriaPageSize);
  const performancePoints = useMemo(() => performanceCoach
    ? improvementTrend(analysis.meetings, performanceCoach) : [], [analysis.meetings, performanceCoach]);
  const latestPerformance = performancePoints.at(-1);
  const ticketReviews = useMemo(() => monthlyReviews.filter((review) => review.criteria.some((criterion) => criterion.rating === 'red' || criterion.rating === 'amber')
    && (!ratingFilter || review.criteria.some((criterion) => criterion.rating === ratingFilter)))
    .sort((left, right) => right.startsAt.localeCompare(left.startsAt) || right.id.localeCompare(left.id)), [monthlyReviews, ratingFilter]);
  const ticketPageCount = Math.ceil(ticketReviews.length / ticketPageSize);
  const currentTicketPage = Math.min(ticketPage, Math.max(1, ticketPageCount));
  const ticketStart = (currentTicketPage - 1) * ticketPageSize;
  const visibleTicketReviews = ticketReviews.slice(ticketStart, ticketStart + ticketPageSize);
  const ticketIdsKey = visibleTicketReviews.map((review) => review.id).join(',');
  useEffect(() => {
    if (!ticketIdsKey) return;
    let active = true;
    setTicketState({ key: ticketIdsKey, tickets: null, error: '' });
    void qualityReviewTickets(ticketIdsKey.split(',')).then((tickets) => {
      if (active) setTicketState({ key: ticketIdsKey, tickets, error: '' });
    }).catch((reason) => {
      if (active) setTicketState({ key: ticketIdsKey, tickets: null, error: reason instanceof Error ? reason.message : 'Quality ticket states could not be loaded.' });
    });
    return () => { active = false; };
  }, [ticketIdsKey, retry]);
  const tickets = ticketState?.key === ticketIdsKey ? ticketState.tickets : null;
  const ticketError = ticketState?.key === ticketIdsKey ? ticketState.error : '';
  const transitions = useMemo(() => [
    { name: 'Resolved', value: movement.resolved, fill: chartColours.resolved },
    { name: 'Improving', value: movement.improving, fill: chartColours.improving },
    { name: 'Repeated', value: movement.repeated, fill: chartColours.repeated },
    { name: 'Worsened', value: movement.worsened, fill: chartColours.worsened },
  ], [movement]);
  const exportReport = async () => {
    setExporting(true); setExportError('');
    try {
      const { downloadCoachEffectivenessReportPdf } = await import('./reportPdf');
      const ratings = ratingFilter ? [ratingFilter] : ['red', 'amber'] as const;
      const sections = ratings.map((rating) => ({ rating: rating === 'red' ? 'Red' as const : 'Amber' as const,
        report: ratingsReport(monthlyReviews, rating) }));
      downloadCoachEffectivenessReportPdf(sections, {
        coach: coaches.find((coach) => coach.email === selectedCoach)?.name ?? 'All coaches',
        form: forms.find((form) => form.key === selectedForm)?.title ?? 'All forms',
        criterion: criteria.find((criterion) => criterion.key === selectedCriterion)?.label ?? 'All criteria',
        month: selectedMonth ? monthLabel(selectedMonth) : 'All months',
        rating: ratingFilter === 'red' ? 'Red' : ratingFilter === 'amber' ? 'Amber' : 'Red and Amber separately',
      });
    } catch (reason) {
      setExportError(reason instanceof Error ? reason.message : 'The report could not be exported.');
    } finally { setExporting(false); }
  };

  return <div className="space-y-5">
      <header className="rounded-2xl border border-primary-100 bg-gradient-to-r from-primary-50 to-background-50 p-6 sm:p-8">
        <p className="text-xs font-semibold uppercase tracking-widest text-primary-700">Quality assurance</p>
        <h1 className="mt-2 font-heading text-2xl font-semibold text-foreground-950">Coach Effectiveness</h1>
        <p className="mt-2 max-w-3xl text-sm text-foreground-600">Track Red and Amber quality form ratings across coach meetings and see whether the same issues improve or recur.</p>
      </header>

      <section aria-label="Coach effectiveness filters" className="flex flex-wrap items-end gap-3 rounded-xl border border-background-200 bg-background-50 p-4">
        <label className="grid min-w-56 gap-1 text-xs font-semibold text-foreground-700">Coach
          <select value={coaches.some((coach) => coach.email === coachChoice) ? coachChoice : ''} onChange={(event) => { setCoachEmail(event.target.value); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
            className="h-10 rounded-lg border border-background-300 bg-background-50 px-3 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <option value="">All coaches</option>
            {coaches.map((coach) => <option key={coach.email} value={coach.email}>{coach.name}</option>)}
          </select>
        </label>
        <label className="grid min-w-56 gap-1 text-xs font-semibold text-foreground-700">Form
          <select value={forms.some((form) => form.key === formChoice) ? formChoice : ''} onChange={(event) => { setFormKey(event.target.value); setCriterionKey(''); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
            className="h-10 rounded-lg border border-background-300 bg-background-50 px-3 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <option value="">All forms</option>
            {forms.map((form) => <option key={form.key} value={form.key}>{form.title}</option>)}
          </select>
        </label>
        <label className="grid min-w-56 gap-1 text-xs font-semibold text-foreground-700">Criterion
          <select value={criteria.some((criterion) => criterion.key === criterionChoice) ? criterionChoice : ''} onChange={(event) => { setCriterionKey(event.target.value); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
            className="h-10 rounded-lg border border-background-300 bg-background-50 px-3 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <option value="">All criteria</option>
            {criteria.map((criterion) => <option key={criterion.key} value={criterion.key}>{criterion.label}{!selectedForm ? ` — ${criterion.formTitle}` : ''}</option>)}
          </select>
        </label>
        <label className="grid min-w-56 gap-1 text-xs font-semibold text-foreground-700">Month
          <select value={months.includes(monthChoice) ? monthChoice : ''} onChange={(event) => { setMonthKey(event.target.value); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
            className="h-10 rounded-lg border border-background-300 bg-background-50 px-3 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <option value="">All months</option>
            {months.map((month) => <option key={month} value={month}>{monthLabel(month)}</option>)}
          </select>
        </label>
        <button type="button" onClick={() => { void exportReport(); }} disabled={loading || !!error || !analysis.meetings.length || exporting}
          className="ml-auto h-10 rounded-lg border border-primary-200 px-4 text-xs font-semibold text-primary-700 hover:bg-primary-50 disabled:opacity-50">{exporting ? 'Preparing PDF…' : 'Export report'}</button>
        <button type="button" onClick={() => { invalidateQualityReviews(); setRetry((value) => value + 1); }} disabled={loading}
          className="h-10 rounded-lg border border-primary-200 px-4 text-xs font-semibold text-primary-700 hover:bg-primary-50 disabled:opacity-50">Refresh</button>
        <p className="w-full text-xs text-foreground-600">The PDF shows {ratingFilter ? `${ratingFilter === 'red' ? 'Red' : 'Amber'} only` : 'Red and Amber in separate sections'}. Green and Gold count in assessed criteria; recurring issues track earlier Red or Amber ratings.</p>
      </section>

      {loading ? <p role="status" className="rounded-xl bg-background-50 p-6 text-sm text-foreground-600">Loading completed quality reviews…</p> : null}
      {error ? <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{error}</p> : null}
      {exportError ? <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{exportError}</p> : null}
      {!loading && !error && !analysis.meetings.length ? <p className="rounded-xl border border-background-200 bg-background-50 p-8 text-center text-sm text-foreground-600">No completed coach quality forms are available for this selection.</p> : null}

      {!loading && !error && analysis.meetings.length ? <div aria-busy={updating || undefined}
        className={`space-y-5 transition-opacity duration-150 ${updating ? 'opacity-60' : ''}`}>
        <section aria-label="Coach effectiveness summary" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-xl border border-background-200 bg-background-50 p-4">
            <p className="text-xs font-semibold text-foreground-600">Meetings reviewed</p>
            <strong className="mt-2 block font-heading text-3xl text-foreground-950">{analysis.meetings.length}</strong>
          </div>
          {(['red', 'amber'] as const).map((rating) => <button key={rating} type="button"
            aria-label={`Filter by ${rating} ratings, ${analysis[rating]}`} aria-pressed={ratingChoice === rating}
            onClick={() => { setRatingFilter((current) => current === rating ? null : rating); setCriteriaPage(1); setTicketPage(1); }}
            className={`rounded-xl border bg-background-50 p-4 text-left transition-colors hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 ${ratingChoice === rating ? rating === 'red' ? 'border-red-500 ring-2 ring-red-200' : 'border-amber-500 ring-2 ring-amber-200' : 'border-background-200'}`}>
            <p className="text-xs font-semibold text-foreground-600">{rating === 'red' ? 'Red ratings' : 'Amber ratings'}</p>
            <strong className="mt-2 block font-heading text-3xl text-foreground-950">{analysis[rating]}</strong>
          </button>)}
          <button type="button" onClick={() => { setCriteriaPage(1); setShowRecurringReport(true); }}
            aria-label={`Open recurring issues report, ${recurringCriteria.length} issues`}
            className="rounded-xl border border-background-200 bg-background-50 p-4 text-left transition-colors hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <p className="text-xs font-semibold text-foreground-600">Recurring issues</p>
            <strong className="mt-2 block font-heading text-3xl text-foreground-950">{recurringCriteria.length}</strong>
          </button>
        </section>
        {ratingFilter ? <p role="status" className="text-xs text-foreground-600">Showing {ratingFilter === 'red' ? 'Red' : 'Amber'} ratings in the meeting chart, change summary, recurring issues, and tickets. The monthly trend still compares both previous Red and Amber ratings. Select the card again to clear the filter.</p> : null}

        <div className="grid gap-4 xl:grid-cols-[minmax(0,1.5fr)_minmax(320px,1fr)]">
          <section aria-labelledby="meeting-rag-heading" className="min-w-0 rounded-xl border border-background-200 bg-background-50 p-5">
            <h2 id="meeting-rag-heading" className="font-heading text-lg font-semibold text-foreground-950">{ratingFilter ? `${ratingFilter === 'red' ? 'Red' : 'Amber'} by meeting` : 'Red, Amber and Green by meeting'}</h2>
            <p className="mt-1 text-xs text-foreground-600">Each bar is one meeting. Scroll horizontally to see the full history.</p>
            <div className="mt-5 overflow-x-auto" role="region" aria-label="Meeting ratings chart" tabIndex={0}>
              <div style={{ width: Math.max(620, analysis.meetings.length * 76), height: 270 }}>
                <MeetingRatingsChart meetings={analysis.meetings} ratingFilter={ratingFilter} />
              </div>
            </div>
            <div className="mt-2 flex gap-4 text-xs text-foreground-600">{(!ratingFilter || ratingFilter === 'red') && <span><i className="mr-1 inline-block size-2 rounded-full bg-red-600" />Red</span>}{(!ratingFilter || ratingFilter === 'amber') && <span><i className="mr-1 inline-block size-2 rounded-full bg-amber-500" />Amber</span>}{!ratingFilter && <span><i className="mr-1 inline-block size-2 rounded-full bg-green-600" />Green</span>}</div>
          </section>

          <section aria-labelledby="movement-heading" className="min-w-0 rounded-xl border border-background-200 bg-background-50 p-5">
            <h2 id="movement-heading" className="font-heading text-lg font-semibold text-foreground-950">Change at the next rated meeting</h2>
            <p className="mt-1 text-xs text-foreground-600">Compares a previously {ratingFilter ? ratingFilter === 'red' ? 'Red' : 'Amber' : 'Red or Amber'} criterion with its next rating.</p>
            <div className="mt-5 h-[270px] min-w-0"><MovementChart transitions={transitions} /></div>
            <p className="mt-2 text-xs text-foreground-500">Red → Amber is improving; Amber → Red is worsened. Green or Gold resolves a previous concern.</p>
          </section>
        </div>

        <section aria-labelledby="performance-heading" className="rounded-xl border border-background-200 bg-background-50 p-5">
          <h2 id="performance-heading" className="font-heading text-lg font-semibold text-foreground-950">Coach improvement and decline trend</h2>
          <p className="mt-1 text-xs text-foreground-600">Each point is one month. Both lines compare the same criteria previously rated Red or Amber, within the selected coach, form and criterion. Improved means Red → Amber, Green or Gold, or Amber → Green or Gold. Declined means Amber → Red. Both percentages use all compared criteria that month; the Red and Amber cards do not change this trend.</p>
          {!performanceCoach ? <p className="mt-5 text-sm text-foreground-600">Select a coach to see a trend without mixing different coaches.</p>
            : !performancePoints.length ? <p className="mt-5 text-sm text-foreground-600">No month has a later rating for a previously Red or Amber criterion yet.</p>
              : <div className="mt-5 overflow-x-auto" role="region" aria-label="Coach improvement trend chart" tabIndex={0}>
                <div style={{ width: Math.max(620, performancePoints.length * 100), height: 270 }}>
                  <PerformanceChart points={performancePoints} />
                </div>
                <div className="mt-2 flex gap-4 text-xs text-foreground-600"><span><i className="mr-1 inline-block size-2 rounded-full bg-primary-700" />Improved %</span><span><i className="mr-1 inline-block size-2 rounded-full bg-red-600" />Declined %</span></div>
                {latestPerformance && <p className="mt-2 text-xs text-foreground-600">Latest month ({monthLabel(latestPerformance.month)}): {latestPerformance.improved} of {latestPerformance.compared} improved ({latestPerformance.performance}%), {latestPerformance.declined} of {latestPerformance.compared} declined ({latestPerformance.declination}%).</p>}
              </div>}
        </section>

        <section aria-labelledby="recurring-heading" aria-hidden={showRecurringReport || undefined} className="rounded-xl border border-background-200 bg-background-50 p-5">
          <h2 id="recurring-heading" className="font-heading text-lg font-semibold text-foreground-950">Criteria with repeated Red or Amber ratings</h2>
          <p className="mt-1 text-xs text-foreground-600">The same criterion in the same form across separate meetings. Repeat rate is times the issue repeated divided by all reviewed meetings for that coach{selectedMonth ? ' in the selected month' : ''}. Earlier meetings establish whether an issue repeated; the latest rating shown is from the selected period.</p>
          {recurringCriteria.length ? <div className="mt-4 overflow-x-auto"><table aria-label="Recurring criteria" className="w-full min-w-[620px] text-left text-sm">
            <thead><tr className="border-b border-background-200 text-xs text-foreground-600"><th className="pb-2 font-semibold">Criterion</th><th className="pb-2 font-semibold">Coach</th><th className="pb-2 font-semibold">Form</th><th className="pb-2 font-semibold">Times this issue repeated</th><th className="pb-2 font-semibold">Repeat rate</th><th className="pb-2 font-semibold">Latest rating</th></tr></thead>
            <tbody>{visibleCriteria.map((item) => <tr key={item.key} className="border-b border-background-100 align-top">
              <td className="py-3 pr-4"><Link className="font-semibold text-primary-700 underline-offset-2 hover:underline" to={`/curriculum/coaching-recordings/reviews?review=${encodeURIComponent(item.lastReviewId)}`}>{item.label}</Link></td>
              <td className="py-3 pr-4 text-foreground-700">{item.coachName}</td><td className="py-3 pr-4 text-foreground-700">{item.formTitle}</td>
              <td className="py-3 pr-4 text-foreground-700">{ratingFilter ? item[ratingFilter === 'red' ? 'redOccurrences' : 'amberOccurrences'] : item.occurrences}</td>
              <td className="py-3 pr-4 text-foreground-700">{Math.round((ratingFilter ? item[ratingFilter === 'red' ? 'redOccurrences' : 'amberOccurrences'] : item.occurrences) / (allMeetingsByCoach.get(item.coachEmail.toLowerCase())?.size || 1) * 100)}%</td>
              <td className="py-3 font-semibold capitalize text-foreground-800">{item.rating}</td>
            </tr>)}</tbody>
          </table></div> : <p className="mt-4 text-sm text-foreground-600">No repeated Red or Amber criteria in these completed reviews.</p>}
          {criteriaPageCount > 1 ? <nav aria-label="Recurring criteria pages" className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-foreground-700">
            <span>Showing {criteriaStart + 1}–{Math.min(criteriaStart + criteriaPageSize, recurringCriteria.length)} of {recurringCriteria.length}</span>
            <div className="flex items-center gap-3">
              <button type="button" onClick={() => setCriteriaPage(currentCriteriaPage - 1)} disabled={currentCriteriaPage === 1}
                className="rounded-lg border border-background-300 px-3 py-2 font-semibold hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50">Previous</button>
              <span aria-live="polite">Page {currentCriteriaPage} of {criteriaPageCount}</span>
              <button type="button" onClick={() => setCriteriaPage(currentCriteriaPage + 1)} disabled={currentCriteriaPage === criteriaPageCount}
                className="rounded-lg border border-background-300 px-3 py-2 font-semibold hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50">Next</button>
            </div>
          </nav> : null}
        </section>

        {showRecurringReport && <QualityModal title="Recurring issues report" onClose={() => setShowRecurringReport(false)}>
          <p className="text-xs text-foreground-600">The same criterion in the same form across separate meetings. Repeat rate is times the issue repeated divided by all reviewed meetings for that coach{selectedMonth ? ' in the selected month' : ''}. Earlier meetings establish whether an issue repeated; the latest rating shown is from the selected period.</p>
          {recurringCriteria.length ? <div className="mt-4 overflow-x-auto"><table aria-label="Recurring criteria" className="w-full min-w-[620px] text-left text-sm">
            <thead><tr className="border-b border-background-200 text-xs text-foreground-600"><th className="pb-2 font-semibold">Criterion</th><th className="pb-2 font-semibold">Coach</th><th className="pb-2 font-semibold">Form</th><th className="pb-2 font-semibold">Times this issue repeated</th><th className="pb-2 font-semibold">Repeat rate</th><th className="pb-2 font-semibold">Latest rating</th></tr></thead>
            <tbody>{visibleCriteria.map((item) => <tr key={item.key} className="border-b border-background-100 align-top">
              <td className="py-3 pr-4"><Link className="font-semibold text-primary-700 underline-offset-2 hover:underline" to={`/curriculum/coaching-recordings/reviews?review=${encodeURIComponent(item.lastReviewId)}`}>{item.label}</Link></td>
              <td className="py-3 pr-4 text-foreground-700">{item.coachName}</td><td className="py-3 pr-4 text-foreground-700">{item.formTitle}</td>
              <td className="py-3 pr-4 text-foreground-700">{ratingFilter ? item[ratingFilter === 'red' ? 'redOccurrences' : 'amberOccurrences'] : item.occurrences}</td>
              <td className="py-3 pr-4 text-foreground-700">{Math.round((ratingFilter ? item[ratingFilter === 'red' ? 'redOccurrences' : 'amberOccurrences'] : item.occurrences) / (allMeetingsByCoach.get(item.coachEmail.toLowerCase())?.size || 1) * 100)}%</td>
              <td className="py-3 font-semibold capitalize text-foreground-800">{item.rating}</td>
            </tr>)}</tbody>
          </table></div> : <p className="mt-4 text-sm text-foreground-600">No repeated Red or Amber criteria in these completed reviews.</p>}
          {criteriaPageCount > 1 ? <nav aria-label="Recurring criteria pages" className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-foreground-700">
            <span>Showing {criteriaStart + 1}–{Math.min(criteriaStart + criteriaPageSize, recurringCriteria.length)} of {recurringCriteria.length}</span>
            <div className="flex items-center gap-3">
              <button type="button" onClick={() => setCriteriaPage(currentCriteriaPage - 1)} disabled={currentCriteriaPage === 1}
                className="rounded-lg border border-background-300 px-3 py-2 font-semibold hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50">Previous</button>
              <span aria-live="polite">Page {currentCriteriaPage} of {criteriaPageCount}</span>
              <button type="button" onClick={() => setCriteriaPage(currentCriteriaPage + 1)} disabled={currentCriteriaPage === criteriaPageCount}
                className="rounded-lg border border-background-300 px-3 py-2 font-semibold hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50">Next</button>
            </div>
          </nav> : null}
        </QualityModal>}

        <section aria-labelledby="tickets-heading" className="rounded-xl border border-background-200 bg-background-50 p-5">
          <h2 id="tickets-heading" className="font-heading text-lg font-semibold text-foreground-950">Quality tickets for Red or Amber reviews</h2>
          <p className="mt-1 text-xs text-foreground-600">One ticket per completed review with a Red or Amber rating. Ticket status is managed by the Quality Team and does not change automatically when ratings improve.</p>
          {ticketError && <p role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">Ticket states are unavailable: {ticketError}</p>}
          {visibleTicketReviews.length ? <div className="mt-4 overflow-x-auto"><table aria-label="Quality ticket reviews" className="w-full min-w-[620px] text-left text-sm">
            <thead><tr className="border-b border-background-200 text-xs text-foreground-600"><th className="pb-2 font-semibold">Meeting</th><th className="pb-2 font-semibold">Coach</th><th className="pb-2 font-semibold">Form</th><th className="pb-2 font-semibold">Quality ticket</th><th className="pb-2 font-semibold">Actions</th></tr></thead>
            <tbody>{visibleTicketReviews.map((review) => {
              const ticket = tickets?.[review.id];
              return <tr key={review.id} className="border-b border-background-100 align-top">
                <td className="py-3 pr-4 text-foreground-700">{meetingDate(review.startsAt)}</td>
                <td className="py-3 pr-4 text-foreground-700">{review.coachName}</td>
                <td className="py-3 pr-4 text-foreground-700">{review.formTitle}</td>
                <td className="py-3 pr-4 text-foreground-700">{!tickets ? ticketError ? 'Unavailable' : 'Loading…' : !ticket ? 'No ticket' : qualityTicketBucket(ticket) === 'unavailable' ? 'Ticket unavailable' : `${ticket.publicId || 'Sync pending'} · ${ticket.status}`}</td>
                <td className="py-3 whitespace-nowrap"><Link className="font-semibold text-primary-700 underline-offset-2 hover:underline" to={`/curriculum/coaching-recordings/reviews?review=${encodeURIComponent(review.id)}`}>View review</Link>
                  {ticket && <button type="button" className="ml-3 rounded font-semibold text-primary-700 underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500" onClick={() => { setTicketDirty(false); setSelectedTicket(review.id); }}>Manage ticket</button>}</td>
              </tr>;
            })}</tbody>
          </table></div> : <p className="mt-4 text-sm text-foreground-600">No completed Red or Amber reviews match this selection.</p>}
          {ticketPageCount > 1 && <nav aria-label="Quality ticket pages" className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-foreground-700">
            <span>Showing {ticketStart + 1}–{Math.min(ticketStart + ticketPageSize, ticketReviews.length)} of {ticketReviews.length}</span>
            <div className="flex items-center gap-3">
              <button type="button" onClick={() => setTicketPage(currentTicketPage - 1)} disabled={currentTicketPage === 1} className="rounded-lg border border-background-300 px-3 py-2 font-semibold hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50">Previous</button>
              <span aria-live="polite">Page {currentTicketPage} of {ticketPageCount}</span>
              <button type="button" onClick={() => setTicketPage(currentTicketPage + 1)} disabled={currentTicketPage === ticketPageCount} className="rounded-lg border border-background-300 px-3 py-2 font-semibold hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50">Next</button>
            </div>
          </nav>}
        </section>
      </div> : null}
      {selectedTicket && <QualityModal title="Quality ticket" onClose={() => {
        if (!ticketBusy && (!ticketDirty || window.confirm('Discard unsaved ticket changes?'))) setSelectedTicket(null);
      }}>
        <FeedbackTicketPanel key={selectedTicket} reviewId={selectedTicket} onDirtyChange={setTicketDirty} onBusyChange={setTicketBusy}
          onSaved={(ticket) => setTicketState((current) => current?.key === ticketIdsKey && current.tickets
            ? { ...current, tickets: { ...current.tickets, [selectedTicket]: { ...current.tickets[selectedTicket], ...ticket } } } : current)} />
      </QualityModal>}
    </div>;
}
