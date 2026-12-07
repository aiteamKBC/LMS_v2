import { memo, useDeferredValue, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { allQualityReviewTickets, coachEffectivenessReviews, invalidateQualityReviews, qualityTicketBucket, type CoachEffectivenessReview, type QualityReviewTicket } from '@/api/coachingQualityReviews';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { BUSINESS_TIME_ZONE } from '@/lib/timeZones';
import { curriculumNavItems } from '@/mocks/navigation';
import QualityModal from '@/pages/coaching-recordings/QualityModal';
import { qualityTicketHref } from '@/pages/curriculum/quality-tickets/links';
import { businessMonth, coachEffectiveness, coachSummaryRows, improvementTrend, inQualityPeriod, ratingsByMonth, ratingsReport, type MonthlyRatings } from './model';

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
const ratingColours = { red: chartColours.red, amber: chartColours.amber, green: chartColours.green, gold: '#c89f4a' };
const ratingOrder = ['green', 'amber', 'red', 'gold'] as const;

const MonthlyRatingsChart = memo(function MonthlyRatingsChart({ months }: { months: MonthlyRatings[] }) {
  const rows = useMemo(() => months.filter((row) => row.assessed > 0).map((row) => ({ ...row,
    label: monthLabel(row.month),
    greenPercent: row.green / row.assessed * 100,
    amberPercent: row.amber / row.assessed * 100,
    redPercent: row.red / row.assessed * 100,
    goldPercent: row.gold / row.assessed * 100,
  })), [months]);
  if (!rows.length) return <p className="py-12 text-center text-sm text-foreground-600">No assessed criteria in this period.</p>;
  return <div className="overflow-x-auto" role="region" aria-label="Ratings by month chart" tabIndex={0}>
    <div style={{ minWidth: 560, height: Math.max(230, rows.length * 48 + 40) }}>
      <ResponsiveContainer width="100%" height="100%"><BarChart data={rows} layout="vertical" margin={{ top: 8, right: 20, left: 12, bottom: 12 }}>
        <CartesianGrid strokeDasharray="3 3" horizontal={false} />
        <XAxis type="number" domain={[0, 100]} ticks={[0, 20, 40, 60, 80, 100]} allowDataOverflow tickFormatter={(value: number) => `${value}%`} />
        <YAxis type="category" dataKey="label" width={75} fontSize={11} />
        <Tooltip contentStyle={tooltipStyle} formatter={(_value, name, item) => {
          const rating = String(name).toLowerCase() as keyof typeof ratingColours;
          const row = item.payload as MonthlyRatings;
          return [`${row[rating]} of ${row.assessed} assessed criteria (${percentage(row[rating], row.assessed)})`, String(name)];
        }} />
        {ratingOrder.map((rating) => <Bar key={rating} dataKey={`${rating}Percent`} name={rating[0].toUpperCase() + rating.slice(1)}
          stackId="ratings" fill={ratingColours[rating]} isAnimationActive={false} />)}
      </BarChart></ResponsiveContainer>
    </div>
    <table className="sr-only" aria-label="Monthly rating counts and percentages"><thead><tr><th>Month</th><th>Assessed criteria</th>{ratingOrder.map((rating) => <th key={rating}>{rating}</th>)}</tr></thead>
      <tbody>{months.map((row) => <tr key={row.month}><th>{monthLabel(row.month)}</th><td>{row.assessed}</td>
        {ratingOrder.map((rating) => <td key={rating}>{row[rating]} ({percentage(row[rating], row.assessed)})</td>)}
      </tr>)}</tbody></table>
  </div>;
});

const MonthlyRagChart = memo(function MonthlyRagChart({ months }: { months: MonthlyRatings[] }) {
  return <ResponsiveContainer width="100%" height="100%"><BarChart data={months} margin={{ top: 8, right: 16, left: 0, bottom: 24 }}>
    <CartesianGrid strokeDasharray="3 3" vertical={false} />
    <XAxis dataKey="month" tickFormatter={monthLabel} fontSize={11} />
    <YAxis allowDecimals={false} fontSize={11} />
    <Tooltip contentStyle={tooltipStyle} labelFormatter={(month) => monthLabel(String(month))} />
    <Bar dataKey="red" name="Red" stackId="rag" fill={chartColours.red} isAnimationActive={false} />
    <Bar dataKey="amber" name="Amber" stackId="rag" fill={chartColours.amber} isAnimationActive={false} />
    <Bar dataKey="green" name="Green" stackId="rag" fill={chartColours.green} isAnimationActive={false} />
  </BarChart></ResponsiveContainer>;
});

type Movement = { name: string; value: number; fill: string };
const MovementChart = memo(function MovementChart({ transitions }: { transitions: Movement[] }) {
  const total = transitions.reduce((sum, item) => sum + item.value, 0);
  if (!total) return <p className="flex h-full items-center justify-center text-center text-sm text-foreground-600">No eligible next rated meeting in this period.</p>;
  return <div className="grid h-full items-center gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(180px,1fr)]">
    <div className="relative h-[220px] min-w-0">
      <ResponsiveContainer width="100%" height="100%"><PieChart>
        <Pie data={transitions.filter((item) => item.value > 0)} dataKey="value" nameKey="name" innerRadius={62} outerRadius={91}
          stroke="none" isAnimationActive={false}>
          {transitions.filter((item) => item.value > 0).map((item) => <Cell key={item.name} fill={item.fill} />)}
        </Pie>
        <Tooltip contentStyle={tooltipStyle} formatter={(value, name) => [`${value} of ${total} compared criteria (${percentage(Number(value), total)})`, String(name)]} />
      </PieChart></ResponsiveContainer>
      <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center"><strong className="font-heading text-2xl">{total}</strong><span className="text-xs text-foreground-600">compared criteria</span></div>
    </div>
    <ul className="space-y-2 text-xs" aria-label="Next review outcomes">
      {transitions.map((item) => <li key={item.name} className="flex items-center gap-2">
        <span className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: item.fill }} />
        <span className="min-w-0 flex-1">{item.name}</span><strong>{item.value}</strong><span className="w-12 text-right">{percentage(item.value, total)}</span>
      </li>)}
    </ul>
  </div>;
});

type PerformancePoint = ReturnType<typeof improvementTrend>[number];
const PerformanceChart = memo(function PerformanceChart({ points }: { points: PerformancePoint[] }) {
  return <ResponsiveContainer width="100%" height="100%"><LineChart data={points} layout="vertical" margin={{ top: 12, right: 24, left: 0, bottom: 24 }}>
    <CartesianGrid strokeDasharray="3 3" horizontal={false} />
    <XAxis type="number" domain={[0, 100]} ticks={[0, 20, 40, 60, 80, 100]} tickFormatter={(value: number) => `${value}%`} fontSize={10} />
    <YAxis type="category" dataKey="month" tickFormatter={monthLabel} width={75} fontSize={11} />
    <Tooltip contentStyle={tooltipStyle} labelFormatter={(label) => monthLabel(String(label))}
      formatter={(_value, name, item) => {
        const point = item.payload as PerformancePoint;
        const numerator = name === 'Improved %' ? point.improved : point.declined;
        return [`${numerator} of ${point.compared} compared criteria (${percentage(numerator, point.compared)})`, String(name)];
      }} />
    <Line type="linear" dataKey="performance" name="Improved %" stroke="none" dot={{ r: 6, fill: '#6b2ca0' }} activeDot={{ r: 8, fill: '#6b2ca0' }} isAnimationActive={false} />
    <Line type="linear" dataKey="declination" name="Declined %" stroke="none" dot={{ r: 6, fill: '#dc3545' }} activeDot={{ r: 8, fill: '#dc3545' }} isAnimationActive={false} />
  </LineChart></ResponsiveContainer>;
});

export default function CoachEffectivenessPage() {
  return <WorkspaceShell role="curriculum" roleLabel="Curriculum Designer" navItems={curriculumNavItems}
    workspaceLabel="Curriculum Studio" pageTitle="Coach Quality" pageSubtitle="Meeting reviews and coaching outcomes"
    breadcrumbCurrentLabel="Coach Quality">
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
  const [startChoice, setStartDate] = useState('');
  const [endChoice, setEndDate] = useState('');
  const [ratingDetails, setRatingDetails] = useState<'red' | 'amber' | null>(null);
  const coachEmail = useDeferredValue(coachChoice);
  const formKey = useDeferredValue(formChoice);
  const criterionKey = useDeferredValue(criterionChoice);
  const monthKey = useDeferredValue(monthChoice);
  const startDate = useDeferredValue(startChoice);
  const endDate = useDeferredValue(endChoice);
  const updating = coachChoice !== coachEmail || formChoice !== formKey || criterionChoice !== criterionKey
    || monthChoice !== monthKey || startChoice !== startDate || endChoice !== endDate;
  const invalidRange = !!startChoice && !!endChoice && startChoice > endChoice;
  const [showRecurringReport, setShowRecurringReport] = useState(false);
  const [criteriaPage, setCriteriaPage] = useState(1);
  const [ticketPage, setTicketPage] = useState(1);
  const [coachSort, setCoachSort] = useState<{ key: 'name' | 'meetings' | 'red' | 'amber' | 'recurring' | 'improvedPercent'; descending: boolean }>({ key: 'red', descending: true });
  const [ticketState, setTicketState] = useState<{ tickets: Record<string, QualityReviewTicket> | null; error: string }>({ tickets: null, error: '' });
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
  const period = useMemo(() => ({ month: selectedMonth, start: startDate, end: endDate }), [selectedMonth, startDate, endDate]);
  const monthlyReviews = useMemo(() => filteredReviews.filter((review) => inQualityPeriod(review.startsAt, period)), [filteredReviews, period]);
  const allMeetingsByCoach = useMemo(() => {
    const meetings = new Map<string, Set<string>>();
    for (const review of reviews) {
      if (!inQualityPeriod(review.startsAt, period)) continue;
      const coach = review.coachEmail.toLowerCase();
      const coachMeetings = meetings.get(coach) ?? new Set<string>();
      coachMeetings.add(review.meetingKey);
      meetings.set(coach, coachMeetings);
    }
    return meetings;
  }, [reviews, period]);
  const analysis = useMemo(() => coachEffectiveness(filteredReviews, '', selectedMonth, period), [filteredReviews, selectedMonth, period]);
  const monthlyRatings = useMemo(() => ratingsByMonth(analysis.meetings), [analysis.meetings]);
  const coachRows = useMemo(() => coachSummaryRows(analysis.meetings, analysis.recurringCriteria)
    .sort((left, right) => {
      const leftValue = left[coachSort.key];
      const rightValue = right[coachSort.key];
      const comparison = coachSort.key === 'name'
        ? left.name.localeCompare(right.name) : Number(leftValue ?? -1) - Number(rightValue ?? -1);
      return (coachSort.descending ? -comparison : comparison) || left.name.localeCompare(right.name);
    }), [analysis.meetings, analysis.recurringCriteria, coachSort]);
  const changeCoachSort = (key: typeof coachSort.key) => setCoachSort((current) => ({
    key, descending: current.key === key ? !current.descending : key !== 'name',
  }));
  const movement = analysis;
  const recurringCriteria = analysis.recurringCriteria;
  const criteriaPageCount = Math.ceil(recurringCriteria.length / criteriaPageSize);
  const currentCriteriaPage = Math.min(criteriaPage, Math.max(1, criteriaPageCount));
  const criteriaStart = (currentCriteriaPage - 1) * criteriaPageSize;
  const visibleCriteria = recurringCriteria.slice(criteriaStart, criteriaStart + criteriaPageSize);
  const performancePoints = useMemo(() => improvementTrend(analysis.meetings, selectedCoach), [analysis.meetings, selectedCoach]);
  const latestPerformance = performancePoints.at(-1);
  // One load of every Quality ticket; the table lists only reviews that actually have one.
  useEffect(() => {
    const controller = new AbortController();
    setTicketState({ tickets: null, error: '' });
    void allQualityReviewTickets(controller.signal).then((items) => {
      if (!controller.signal.aborted) setTicketState({ tickets: Object.fromEntries(items.map((item) => [item.reviewId, item.ticket])), error: '' });
    }).catch((reason) => {
      if (!controller.signal.aborted) setTicketState({ tickets: null, error: reason instanceof Error ? reason.message : 'Quality tickets could not be loaded.' });
    });
    return () => controller.abort();
  }, [retry]);
  const tickets = ticketState.tickets;
  const ticketError = ticketState.error;
  // Red or Amber in the current selection (coach, form, criterion, period) and a ticket exists.
  const ticketReviews = useMemo(() => tickets ? monthlyReviews.filter((review) => tickets[review.id]
    && review.criteria.some((criterion) => criterion.rating === 'red' || criterion.rating === 'amber'))
    .sort((left, right) => right.startsAt.localeCompare(left.startsAt) || right.id.localeCompare(left.id)) : [], [monthlyReviews, tickets]);
  const openTicketCount = tickets ? ticketReviews.filter((review) => qualityTicketBucket(tickets[review.id]) === 'open').length : 0;
  const ticketPageCount = Math.ceil(ticketReviews.length / ticketPageSize);
  const currentTicketPage = Math.min(ticketPage, Math.max(1, ticketPageCount));
  const ticketStart = (currentTicketPage - 1) * ticketPageSize;
  const visibleTicketReviews = ticketReviews.slice(ticketStart, ticketStart + ticketPageSize);
  const detailReport = useMemo(() => ratingDetails ? ratingsReport(monthlyReviews, ratingDetails) : null, [monthlyReviews, ratingDetails]);
  const detailMeetings = ratingDetails ? analysis.meetings.filter((meeting) => meeting[ratingDetails] > 0).length : 0;
  const detailMeetingsByCoach = useMemo(() => {
    const counts = new Map<string, number>();
    if (ratingDetails) for (const meeting of analysis.meetings) {
      if (meeting[ratingDetails] > 0) {
        const coach = meeting.coachEmail.toLowerCase();
        counts.set(coach, (counts.get(coach) ?? 0) + 1);
      }
    }
    return counts;
  }, [analysis.meetings, ratingDetails]);
  const detailIssues = ratingDetails ? recurringCriteria.filter((item) => item[ratingDetails === 'red' ? 'redOccurrences' : 'amberOccurrences'] > 0) : [];
  const topCoach = useMemo(() => selectedCoach ? null : coachRows.reduce<(typeof coachRows)[number] | null>(
    (best, row) => row.red > 0 && (!best || row.red > best.red) ? row : best, null), [coachRows, selectedCoach]);
  const jumpTo = (id: string) => document.getElementById(id)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
  const transitions = useMemo(() => [
    { name: 'Resolved', value: movement.resolved, fill: chartColours.resolved },
    { name: 'Improved', value: movement.improving, fill: chartColours.improving },
    { name: 'Repeated', value: movement.repeated, fill: chartColours.repeated },
    { name: 'Worsened', value: movement.worsened, fill: chartColours.worsened },
  ], [movement]);
  const exportReport = async (rating?: 'red' | 'amber') => {
    setExporting(true); setExportError('');
    try {
      const { downloadCoachEffectivenessReportPdf } = await import('./reportPdf');
      const ratings = rating ? [rating] : ['red', 'amber'] as const;
      const sections = ratings.map((rating) => ({ rating: rating === 'red' ? 'Red' as const : 'Amber' as const,
        report: ratingsReport(monthlyReviews, rating) }));
      downloadCoachEffectivenessReportPdf(sections, {
        coach: coaches.find((coach) => coach.email === selectedCoach)?.name ?? 'All coaches',
        form: forms.find((form) => form.key === selectedForm)?.title ?? 'All forms',
        criterion: criteria.find((criterion) => criterion.key === selectedCriterion)?.label ?? 'All criteria',
        month: `${selectedMonth ? monthLabel(selectedMonth) : 'All months'}${startDate || endDate ? `; dates ${startDate || 'earliest'} to ${endDate || 'latest'}` : ''}`,
        rating: rating === 'red' ? 'Red' : rating === 'amber' ? 'Amber' : 'Red and Amber separately',
      });
    } catch (reason) {
      setExportError(reason instanceof Error ? reason.message : 'The report could not be exported.');
    } finally { setExporting(false); }
  };

  return <div className="mx-auto w-full max-w-[1600px] space-y-4">
      <header className="rounded-2xl border border-background-200 bg-background-50 p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-center gap-4">
            <span className="flex size-14 shrink-0 items-center justify-center rounded-xl bg-primary-100 text-2xl text-primary-700" aria-hidden="true"><i className="ri-bar-chart-grouped-line" /></span>
            <div><h1 className="font-heading text-3xl font-semibold text-foreground-950">Coach Quality</h1>
              <p className="mt-1 text-sm text-foreground-600">Meeting reviews and coaching outcomes</p></div>
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <label className="grid gap-1 text-xs font-semibold text-foreground-700">From date
              <input type="date" value={startChoice} onChange={(event) => { setStartDate(event.target.value); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
                aria-invalid={invalidRange || undefined} className="h-10 rounded-lg border border-background-300 bg-background-50 px-2 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500" />
            </label>
            <label className="grid gap-1 text-xs font-semibold text-foreground-700">To date
              <input type="date" value={endChoice} onChange={(event) => { setEndDate(event.target.value); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
                aria-invalid={invalidRange || undefined} className="h-10 rounded-lg border border-background-300 bg-background-50 px-2 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500" />
            </label>
            <button type="button" onClick={() => { void exportReport(); }} disabled={loading || !!error || invalidRange || !analysis.meetings.length || exporting}
              className="h-10 rounded-lg bg-primary-700 px-4 text-sm font-semibold text-white hover:bg-primary-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 disabled:opacity-50"><i className="ri-download-line mr-1" aria-hidden="true" />{exporting ? 'Preparing PDF…' : 'Export report'}</button>
            <button type="button" onClick={() => { invalidateQualityReviews(); setRetry((value) => value + 1); }} disabled={loading}
              className="h-10 rounded-lg border border-primary-200 px-3 text-sm font-semibold text-primary-700 hover:bg-primary-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500 disabled:opacity-50">Refresh</button>
          </div>
        </div>
        <p className="mt-5 flex items-start gap-2 text-sm text-foreground-600"><i className="ri-information-line text-base text-primary-700" aria-hidden="true" /><span><strong className="text-red-700">Red</strong> = needs urgent work · <strong className="text-amber-700">Amber</strong> = needs some work · <strong className="text-green-700">Green</strong> = good. Numbers count rated criteria, not meetings. Click any card or coach name to see the details.</span></p>
      </header>

      <section aria-label="Coach effectiveness filters" className="grid gap-3 rounded-xl border border-background-200 bg-background-50 p-4 sm:grid-cols-2 xl:grid-cols-4">
        <label className="grid min-w-0 gap-1 text-xs font-semibold text-foreground-700">Coach
          <select value={coaches.some((coach) => coach.email === coachChoice) ? coachChoice : ''} onChange={(event) => { setCoachEmail(event.target.value); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
            className="h-10 rounded-lg border border-background-300 bg-background-50 px-3 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <option value="">All coaches</option>
            {coaches.map((coach) => <option key={coach.email} value={coach.email}>{coach.name}</option>)}
          </select>
        </label>
        <label className="grid min-w-0 gap-1 text-xs font-semibold text-foreground-700">Form
          <select value={forms.some((form) => form.key === formChoice) ? formChoice : ''} onChange={(event) => { setFormKey(event.target.value); setCriterionKey(''); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
            className="h-10 rounded-lg border border-background-300 bg-background-50 px-3 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <option value="">All forms</option>
            {forms.map((form) => <option key={form.key} value={form.key}>{form.title}</option>)}
          </select>
        </label>
        <label className="grid min-w-0 gap-1 text-xs font-semibold text-foreground-700">Criterion
          <select value={criteria.some((criterion) => criterion.key === criterionChoice) ? criterionChoice : ''} onChange={(event) => { setCriterionKey(event.target.value); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
            className="h-10 rounded-lg border border-background-300 bg-background-50 px-3 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <option value="">All criteria</option>
            {criteria.map((criterion) => <option key={criterion.key} value={criterion.key}>{criterion.label}{!selectedForm ? ` — ${criterion.formTitle}` : ''}</option>)}
          </select>
        </label>
        <label className="grid min-w-0 gap-1 text-xs font-semibold text-foreground-700">Month
          <select value={months.includes(monthChoice) ? monthChoice : ''} onChange={(event) => { setMonthKey(event.target.value); setCriteriaPage(1); setTicketPage(1); }} disabled={loading || !!error}
            className="h-10 rounded-lg border border-background-300 bg-background-50 px-3 text-sm font-normal text-foreground-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <option value="">All months</option>
            {months.map((month) => <option key={month} value={month}>{monthLabel(month)}</option>)}
          </select>
        </label>
      </section>

      {loading ? <p role="status" className="rounded-xl bg-background-50 p-6 text-sm text-foreground-600">Loading completed quality reviews…</p> : null}
      {error ? <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{error}</p> : null}
      {invalidRange ? <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">From date must be on or before To date.</p> : null}
      {exportError ? <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{exportError}</p> : null}
      {!loading && !error && !invalidRange && !analysis.meetings.length ? <p className="rounded-xl border border-background-200 bg-background-50 p-8 text-center text-sm text-foreground-600">No completed coach quality forms are available for this selection.</p> : null}

      {!loading && !error && !invalidRange && analysis.meetings.length ? <div aria-busy={updating || undefined}
        className={`space-y-5 transition-opacity duration-150 ${updating ? 'opacity-60' : ''}`}>
        <section aria-label="What needs you now" className="rounded-xl border border-background-200 bg-background-50 p-4 shadow-sm sm:p-5">
          <h2 className="font-heading text-lg font-semibold text-foreground-950">What needs you now</h2>
          {topCoach || openTicketCount || recurringCriteria.length ? <div className="mt-3 grid gap-3 md:grid-cols-3">
            {topCoach && <button type="button" onClick={() => { setCoachEmail(topCoach.email); setCriteriaPage(1); setTicketPage(1); }}
              aria-label={`Show only ${topCoach.name}: most Red ratings, ${topCoach.red}`}
              className="flex min-h-16 items-center gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-left text-sm font-semibold text-red-900 hover:brightness-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
              <i className="ri-user-heart-line text-2xl" aria-hidden="true" /><span className="min-w-0 flex-1">{topCoach.name} has the most Red ratings ({topCoach.red}). Start here.</span><span aria-hidden="true">Show →</span></button>}
            {openTicketCount > 0 && <button type="button" onClick={() => jumpTo('tickets-heading')}
              className="flex min-h-16 items-center gap-3 rounded-xl border border-amber-200 bg-amber-50 p-4 text-left text-sm font-semibold text-amber-950 hover:brightness-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
              <i className="ri-ticket-2-line text-2xl" aria-hidden="true" /><span className="min-w-0 flex-1"><strong className="mr-1 text-xl">{openTicketCount}</strong>open Quality tickets to follow up</span><span aria-hidden="true">Show →</span></button>}
            {recurringCriteria.length > 0 && <button type="button" onClick={() => { setCriteriaPage(1); setShowRecurringReport(true); }}
              aria-label={`Show issues that keep coming back, ${recurringCriteria.length}`}
              className="flex min-h-16 items-center gap-3 rounded-xl border border-primary-200 bg-primary-50 p-4 text-left text-sm font-semibold text-primary-900 hover:brightness-95 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
              <i className="ri-repeat-line text-2xl" aria-hidden="true" /><span className="min-w-0 flex-1"><strong className="mr-1 text-xl">{recurringCriteria.length}</strong>issues keep coming back</span><span aria-hidden="true">Show →</span></button>}
          </div> : <p className="mt-2 flex items-center gap-2 text-sm font-semibold text-green-800"><i className="ri-checkbox-circle-line text-xl" aria-hidden="true" />Nothing needs you right now for this selection.</p>}
        </section>

        <section aria-label="Coach effectiveness summary" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <button type="button" onClick={() => jumpTo('coaches-support-heading')}
            aria-label={`Go to coaches to support, ${analysis.meetings.length} meetings reviewed`}
            className="flex items-center gap-4 rounded-xl border border-background-200 bg-background-50 p-4 text-left shadow-sm transition-colors hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <span className="flex size-12 shrink-0 items-center justify-center rounded-lg bg-primary-100 text-2xl text-primary-700" aria-hidden="true"><i className="ri-calendar-check-line" /></span>
            <span><span className="block text-sm font-semibold text-foreground-900">Meetings reviewed</span>
              <strong className="mt-1 block font-heading text-3xl text-foreground-950">{analysis.meetings.length}</strong>
              <span className="block text-xs text-foreground-500">Completed meetings. Click to see each coach</span></span>
          </button>
          {(['red', 'amber'] as const).map((rating) => <button key={rating} type="button"
            aria-label={`Open ${rating} ratings details, ${analysis[rating]}`} aria-haspopup="dialog"
            onClick={() => setRatingDetails(rating)}
            className="flex items-center gap-4 rounded-xl border border-background-200 bg-background-50 p-4 text-left shadow-sm transition-colors hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <span className={`flex size-12 shrink-0 items-center justify-center rounded-lg text-2xl ${rating === 'red' ? 'bg-red-100 text-red-600' : 'bg-amber-100 text-amber-600'}`} aria-hidden="true"><i className={rating === 'red' ? 'ri-error-warning-line' : 'ri-alert-line'} /></span>
            <span><span className="block text-sm font-semibold text-foreground-900">{rating === 'red' ? 'Red ratings' : 'Amber ratings'}</span>
              <strong className="mt-1 block font-heading text-3xl text-foreground-950">{analysis[rating]}</strong>
              <span className="block text-xs text-foreground-500">Criteria rated {rating === 'red' ? 'Red' : 'Amber'}. Click for details</span></span>
          </button>)}
          <button type="button" onClick={() => { setCriteriaPage(1); setShowRecurringReport(true); }}
            aria-label={`Open recurring issues report, ${recurringCriteria.length} issues`}
            className="flex items-center gap-4 rounded-xl border border-background-200 bg-background-50 p-4 text-left shadow-sm transition-colors hover:bg-background-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">
            <span className="flex size-12 shrink-0 items-center justify-center rounded-lg bg-green-100 text-2xl text-green-700" aria-hidden="true"><i className="ri-stack-line" /></span>
            <span><span className="block text-sm font-semibold text-foreground-900">Recurring issues</span>
              <strong className="mt-1 block font-heading text-3xl text-foreground-950">{recurringCriteria.length}</strong>
              <span className="block text-xs text-foreground-500">Same issue flagged again. Click for the list</span></span>
          </button>
        </section>

        <div className="grid gap-4 lg:grid-cols-2">
          <section aria-labelledby="monthly-ratings-heading" className="min-w-0 rounded-xl border border-background-200 bg-background-50 p-5 shadow-sm">
            <h2 id="monthly-ratings-heading" className="flex items-center gap-2 font-heading text-lg font-semibold text-foreground-950"><i className="ri-bar-chart-grouped-line text-primary-700" aria-hidden="true" />Ratings by month</h2>
            <p className="mt-1 text-xs text-foreground-600">Share of assessed criteria; hover for counts and percentages.</p>
            <div className="mt-5"><MonthlyRatingsChart months={monthlyRatings} /></div>
            {monthlyRatings.some((row) => row.assessed === 0) && <p className="mt-3 text-xs text-foreground-600">No assessments: {monthlyRatings.filter((row) => row.assessed === 0).map((row) => monthLabel(row.month)).join(', ')}.</p>}
            <div className="mt-3 flex flex-wrap gap-4 text-xs text-foreground-600">{ratingOrder.map((rating) => <span key={rating} className="flex items-center gap-1"><i className="inline-block size-2 rounded-full" style={{ backgroundColor: ratingColours[rating] }} />{rating[0].toUpperCase() + rating.slice(1)}</span>)}</div>
          </section>

          <section aria-labelledby="movement-heading" className="min-w-0 rounded-xl border border-background-200 bg-background-50 p-5 shadow-sm">
            <h2 id="movement-heading" className="flex items-center gap-2 font-heading text-lg font-semibold text-foreground-950"><i className="ri-list-check-3 text-primary-700" aria-hidden="true" />What happened at the next review?</h2>
            <p className="mt-1 text-xs text-foreground-600">Previously Red or Amber criteria at their next rated meeting.</p>
            <div className="mt-5 h-[270px] min-w-0"><MovementChart transitions={transitions} /></div>
            <p className="mt-2 text-xs text-foreground-500">Red → Amber is improving; Amber → Red is worsened. Green or Gold resolves a previous concern.</p>
          </section>
        </div>

        <div className="grid gap-4 lg:grid-cols-2">
        <section aria-labelledby="performance-heading" className="min-w-0 rounded-xl border border-background-200 bg-background-50 p-5 shadow-sm">
          <h2 id="performance-heading" className="flex items-center gap-2 font-heading text-lg font-semibold text-foreground-950"><i className="ri-line-chart-line text-primary-700" aria-hidden="true" />Improvement and decline</h2>
          <p className="mt-1 text-xs text-foreground-600">Monthly improvement and decline among previously Red or Amber criteria. Both rates use compared criteria.</p>
          {!performancePoints.length ? <p className="mt-5 text-sm text-foreground-600">No month has a later rating for a previously Red or Amber criterion yet.</p>
              : <div className="mt-5 overflow-x-auto" role="region" aria-label="Coach improvement trend chart" tabIndex={0}>
                <div style={{ minWidth: 420, height: Math.max(240, performancePoints.length * 48 + 45) }}>
                  <PerformanceChart points={performancePoints} />
                </div>
                <div className="mt-2 flex gap-4 text-xs text-foreground-600"><span><i className="mr-1 inline-block size-2 rounded-full bg-primary-700" />Improved %</span><span><i className="mr-1 inline-block size-2 rounded-full bg-red-600" />Declined %</span></div>
                <p className="mt-1 text-xs text-foreground-500">Percentage of compared criteria</p>
                {latestPerformance && <p className="mt-2 text-xs text-foreground-600">Latest month ({monthLabel(latestPerformance.month)}): {latestPerformance.improved} of {latestPerformance.compared} improved ({latestPerformance.performance}%), {latestPerformance.declined} of {latestPerformance.compared} declined ({latestPerformance.declination}%).</p>}
                <table className="sr-only" aria-label="Monthly improvement and decline data"><thead><tr><th>Month</th><th>Compared criteria</th><th>Improved</th><th>Declined</th></tr></thead>
                  <tbody>{performancePoints.map((point) => <tr key={point.month}><th>{monthLabel(point.month)}</th><td>{point.compared}</td><td>{point.improved} ({point.performance}%)</td><td>{point.declined} ({point.declination}%)</td></tr>)}</tbody></table>
              </div>}
        </section>

        <section aria-labelledby="coaches-support-heading" className="min-w-0 rounded-xl border border-background-200 bg-background-50 p-5 shadow-sm">
          <h2 id="coaches-support-heading" className="scroll-mt-24 flex items-center gap-2 font-heading text-lg font-semibold text-foreground-950"><i className="ri-group-line text-primary-700" aria-hidden="true" />Coaches to support</h2>
          <p className="mt-1 text-xs text-foreground-600">Most Red ratings first. Click a coach's name to see only their results. Trend shows how many earlier Red or Amber criteria got better or worse.</p>
          {coachRows.length ? <div className="mt-4 max-h-[360px] overflow-auto"><table aria-label="Coaches to support" className="w-full min-w-[620px] text-left text-sm">
            <thead><tr className="border-b border-background-200 text-xs text-foreground-600">
              {([
                ['name', 'Coach'], ['meetings', 'Meetings reviewed'], ['red', 'Red'], ['amber', 'Amber'],
                ['recurring', 'Repeated issues'], ['improvedPercent', 'Trend'],
              ] as const).map(([key, label]) => <th key={key} scope="col" className="pb-2 pr-3 font-semibold"
                aria-sort={coachSort.key === key ? coachSort.descending ? 'descending' : 'ascending' : 'none'}>
                <button type="button" onClick={() => changeCoachSort(key)} className="rounded text-left hover:text-primary-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500">{label} <span aria-hidden="true">{coachSort.key === key ? coachSort.descending ? '↓' : '↑' : '↕'}</span></button>
              </th>)}</tr></thead>
            <tbody>{coachRows.map((row) => <tr key={row.email} className="border-b border-background-100 align-top">
              <th scope="row" className="py-3 pr-3 font-semibold"><button type="button" onClick={() => { setCoachEmail(row.email); setCriteriaPage(1); setTicketPage(1); }}
                className="rounded text-left text-primary-700 underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500" aria-label={`View ${row.name} coach analysis`}>{row.name}</button></th>
              <td className="py-3 pr-3">{row.meetings}</td><td className="py-3 pr-3">{row.red}</td><td className="py-3 pr-3">{row.amber}</td><td className="py-3 pr-3">{row.recurring}</td>
              <td className="py-3 pr-3">{row.improvedPercent === null ? 'No comparison' : <><span className="block text-green-700">↑ {row.improvedPercent}% improved</span><span className="block text-red-700">↓ {row.declinedPercent}% declined</span><span className="text-xs text-foreground-500">{row.improved} improved, {row.declined} declined / {row.compared} compared criteria</span></>}</td>
            </tr>)}</tbody>
          </table></div> : <p className="mt-4 text-sm text-foreground-600">No coaches have reviewed meetings for this selection.</p>}
        </section>
        </div>

        <section aria-labelledby="meeting-rag-heading" className="min-w-0 rounded-xl border border-background-200 bg-background-50 p-5">
          <h2 id="meeting-rag-heading" className="font-heading text-lg font-semibold text-foreground-950">Red, Amber and Green by month</h2>
          <p className="mt-1 text-xs text-foreground-600">Each bar combines assessed criteria from all selected coach meetings in that month. The coloured segments show rating counts, not learners or percentages.</p>
          <div className="mt-5 overflow-x-auto" role="region" aria-label="Monthly Red Amber and Green chart" tabIndex={0}>
            <div style={{ width: Math.max(620, monthlyRatings.length * 76), height: 270 }}>
              <MonthlyRagChart months={monthlyRatings} />
            </div>
            <table className="sr-only" aria-label="Monthly Red Amber and Green counts"><thead><tr><th>Month</th><th>Red</th><th>Amber</th><th>Green</th></tr></thead>
              <tbody>{monthlyRatings.map((row) => <tr key={row.month}><th>{monthLabel(row.month)}</th><td>{row.red}</td><td>{row.amber}</td><td>{row.green}</td></tr>)}</tbody></table>
          </div>
          <div className="mt-2 flex gap-4 text-xs text-foreground-600"><span><i className="mr-1 inline-block size-2 rounded-full bg-red-600" />Red</span><span><i className="mr-1 inline-block size-2 rounded-full bg-amber-500" />Amber</span><span><i className="mr-1 inline-block size-2 rounded-full bg-green-600" />Green</span></div>
        </section>

        <section aria-labelledby="recurring-heading" aria-hidden={showRecurringReport || undefined} className="rounded-xl border border-background-200 bg-background-50 p-5">
          <h2 id="recurring-heading" className="font-heading text-lg font-semibold text-foreground-950">Criteria with repeated Red or Amber ratings</h2>
          <p className="mt-1 text-xs text-foreground-600">The same criterion in the same form across separate meetings. Repeat rate is times the issue repeated divided by all reviewed meetings for that coach{selectedMonth ? ' in the selected month' : ''}. Earlier meetings establish whether an issue repeated; the latest rating shown is from the selected period.</p>
          {recurringCriteria.length ? <div className="mt-4 overflow-x-auto"><table aria-label="Recurring criteria" className="w-full min-w-[620px] text-left text-sm">
            <thead><tr className="border-b border-background-200 text-xs text-foreground-600"><th className="pb-2 font-semibold">Criterion</th><th className="pb-2 font-semibold">Coach</th><th className="pb-2 font-semibold">Form</th><th className="pb-2 font-semibold">Times this issue repeated</th><th className="pb-2 font-semibold">Repeat rate</th><th className="pb-2 font-semibold">Latest rating</th></tr></thead>
            <tbody>{visibleCriteria.map((item) => <tr key={item.key} className="border-b border-background-100 align-top">
              <td className="py-3 pr-4"><Link className="font-semibold text-primary-700 underline-offset-2 hover:underline" to={`/curriculum/coaching-recordings/reviews?review=${encodeURIComponent(item.lastReviewId)}`}>{item.label}</Link></td>
              <td className="py-3 pr-4 text-foreground-700">{item.coachName}</td><td className="py-3 pr-4 text-foreground-700">{item.formTitle}</td>
              <td className="py-3 pr-4 text-foreground-700">{item.occurrences}</td>
              <td className="py-3 pr-4 text-foreground-700">{Math.round(item.occurrences / (allMeetingsByCoach.get(item.coachEmail.toLowerCase())?.size || 1) * 100)}%</td>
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
              <td className="py-3 pr-4 text-foreground-700">{item.occurrences}</td>
              <td className="py-3 pr-4 text-foreground-700">{Math.round(item.occurrences / (allMeetingsByCoach.get(item.coachEmail.toLowerCase())?.size || 1) * 100)}%</td>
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
          <h2 id="tickets-heading" className="scroll-mt-24 font-heading text-lg font-semibold text-foreground-950">Quality review tickets</h2>
          <p className="mt-1 text-xs text-foreground-600">Only reviews that have a Quality ticket. A ticket is created for every completed review with a Red or Amber rating, and stays open until the Quality Team closes it.</p>
          {ticketError && <p role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">Quality tickets are unavailable: {ticketError}</p>}
          {!tickets && !ticketError && <p role="status" className="mt-4 text-sm text-foreground-600">Loading Quality tickets…</p>}
          {visibleTicketReviews.length ? <div className="mt-4 overflow-x-auto"><table aria-label="Quality ticket reviews" className="w-full min-w-[620px] text-left text-sm">
            <thead><tr className="border-b border-background-200 text-xs text-foreground-600"><th className="pb-2 font-semibold">Meeting</th><th className="pb-2 font-semibold">Coach</th><th className="pb-2 font-semibold">Form</th><th className="pb-2 font-semibold">Quality ticket</th><th className="pb-2 font-semibold">Actions</th></tr></thead>
            <tbody>{visibleTicketReviews.map((review) => {
              const ticket = tickets?.[review.id];
              return <tr key={review.id} className="border-b border-background-100 align-top">
                <td className="py-3 pr-4 text-foreground-700">{meetingDate(review.startsAt)}</td>
                <td className="py-3 pr-4 text-foreground-700">{review.coachName}</td>
                <td className="py-3 pr-4 text-foreground-700">{review.formTitle}</td>
                <td className="py-3 pr-4 text-foreground-700">{!ticket || qualityTicketBucket(ticket) === 'unavailable' ? 'Ticket unavailable' : `${ticket.publicId || 'Sync pending'} · ${ticket.status}`}</td>
                <td className="py-3 whitespace-nowrap"><Link className="inline-flex min-h-10 items-center rounded-lg border border-primary-300 bg-white px-4 text-sm font-semibold text-primary-900 hover:bg-primary-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500" to={`/curriculum/coaching-recordings/reviews?review=${encodeURIComponent(review.id)}`}>View review</Link>
                  {ticket && <Link className="ml-2 inline-flex min-h-10 items-center rounded-lg bg-primary-700 px-4 text-sm font-semibold text-white hover:bg-primary-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500" to={qualityTicketHref(review.id)}>Manage ticket</Link>}</td>
              </tr>;
            })}</tbody>
          </table></div> : tickets ? <p className="mt-4 text-sm text-foreground-600">No reviews with a Quality ticket match this selection.</p> : null}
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
      {ratingDetails && detailReport && <QualityModal title={`${ratingDetails === 'red' ? 'Red' : 'Amber'} ratings details`} onClose={() => setRatingDetails(null)}
        footer={<button type="button" onClick={() => { void exportReport(ratingDetails); }} disabled={exporting}
          className="rounded-lg bg-primary-700 px-4 py-2 text-sm font-semibold text-white hover:bg-primary-800 disabled:opacity-50">{exporting ? 'Preparing PDF…' : `Export ${ratingDetails} report as PDF`}</button>}>
        <div className="space-y-5 text-sm text-foreground-700">
          <p>Only {ratingDetails === 'red' ? 'Red' : 'Amber'} details are shown here. The dashboard behind this window still includes every rating in the selected coach, form, criterion and period.</p>
          {exportError && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-800">{exportError}</p>}
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-lg border border-background-200 bg-white p-4"><p>Rated criteria</p><strong className="font-heading text-2xl text-foreground-950">{detailReport.flagged}</strong><p className="text-xs">of {detailReport.assessed} assessed ({percentage(detailReport.flagged, detailReport.assessed)})</p></div>
            <div className="rounded-lg border border-background-200 bg-white p-4"><p>Meetings with this rating</p><strong className="font-heading text-2xl text-foreground-950">{detailMeetings}</strong></div>
            <div className="rounded-lg border border-background-200 bg-white p-4"><p>Recurring issues with this rating</p><strong className="font-heading text-2xl text-foreground-950">{detailIssues.length}</strong></div>
          </div>
          <section><h3 className="font-heading font-semibold text-foreground-950">By month</h3>
            <div className="mt-2 overflow-x-auto"><table aria-label="Rating details by month" className="w-full min-w-[400px] text-left">
              <thead><tr className="border-b border-background-200"><th className="py-2">Month</th><th>Rated criteria</th><th>All assessed</th><th>Rate</th></tr></thead>
              <tbody>{monthlyRatings.map((row) => <tr key={row.month} className="border-b border-background-100"><th scope="row" className="py-2 font-normal">{monthLabel(row.month)}</th><td>{row[ratingDetails]}</td><td>{row.assessed}</td><td>{percentage(row[ratingDetails], row.assessed)}</td></tr>)}</tbody>
            </table></div>
          </section>
          <section><h3 className="font-heading font-semibold text-foreground-950">By coach</h3>
            <div className="mt-2 overflow-x-auto"><table aria-label="Rating details by coach" className="w-full min-w-[400px] text-left">
              <thead><tr className="border-b border-background-200"><th className="py-2">Coach</th><th>Rated criteria</th><th>Meetings with this rating</th></tr></thead>
              <tbody>{coachRows.filter((row) => row[ratingDetails] > 0).map((row) => <tr key={row.email} className="border-b border-background-100"><th scope="row" className="py-2 font-normal">{row.name}</th><td>{row[ratingDetails]}</td><td>{detailMeetingsByCoach.get(row.email) ?? 0}</td></tr>)}</tbody>
            </table></div>
          </section>
          <section><h3 className="font-heading font-semibold text-foreground-950">By form and criterion</h3>
            {detailReport.forms.filter((form) => form.flagged > 0).map((form) => <details key={form.key} className="mt-2 rounded-lg border border-background-200 bg-white p-3">
              <summary className="cursor-pointer font-semibold">{form.title}: {form.flagged} of {form.assessed} assessed ({percentage(form.flagged, form.assessed)})</summary>
              <div className="mt-3 overflow-x-auto"><table aria-label={`${form.title} ${ratingDetails} criteria`} className="w-full min-w-[420px] text-left">
                <thead><tr className="border-b border-background-200"><th className="py-2">Criterion</th><th>Ratings / assessed</th><th>Rate</th></tr></thead>
                <tbody>{form.criteria.filter((criterion) => criterion.flagged > 0).map((criterion) => <tr key={criterion.key} className="border-b border-background-100"><th scope="row" className="py-2 font-normal">{criterion.label}</th><td>{criterion.flagged} / {criterion.assessed}</td><td>{percentage(criterion.flagged, criterion.assessed)}</td></tr>)}</tbody>
              </table></div>
            </details>)}
            {!detailReport.flagged && <p className="mt-2 text-foreground-600">No {ratingDetails} ratings match this selection.</p>}
          </section>
          {detailIssues.length > 0 && <section><h3 className="font-heading font-semibold text-foreground-950">Recurring issues</h3>
            <ul className="mt-2 space-y-2">{detailIssues.slice(0, 20).map((item) => <li key={item.key}><Link className="text-primary-700 hover:underline" to={`/curriculum/coaching-recordings/reviews?review=${encodeURIComponent(item.lastReviewId)}`}>{item.label}</Link> · {item.coachName} · {item[ratingDetails === 'red' ? 'redOccurrences' : 'amberOccurrences']} repeats</li>)}</ul>
            {detailIssues.length > 20 && <p className="mt-2 text-xs">Showing 20 of {detailIssues.length} recurring issues. The full list is below the dashboard.</p>}
          </section>}
        </div>
      </QualityModal>}
    </div>;
}
