import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { useMemo } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { ArrowUpRight, CalendarDays, CheckCircle2, FileText } from 'lucide-react';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { roleNavMap } from '@/mocks/navigation';
import { useResolvedLearner } from '@/hooks/useMyLearner';
import { useExtraActivities } from '@/api/extraActivities';
import { AssignmentDetailsCard } from './AssignmentDetailsCard';
import { assignmentToday, defaultAssignmentMonth, groupMonthlyAssignments, isOverdueAssignment, monthName, statusLabels } from './model';
import { useMonthlyAssignmentPlan } from './useMonthlyAssignmentPlan';
import { useMonthlySubmission } from './useMonthlySubmission';
import styles from './monthlySubmission.module.css';
import { ExtraActivityInfo } from '@/components/feature/ExtraActivityInfo';
import { FeedbackUpdatedLabel } from '@/components/feature/FeedbackUpdatedLabel';
import { FormattedFeedback } from '@/components/feature/FormattedFeedback';
import { assignmentMonth } from '../my-learning/assignmentMonth';
import { useHistoricalAssignments, type HistoricalAssignment } from './useHistoricalAssignments';
import { HistoricalAssignmentDetails } from './HistoricalAssignmentDetails';

const extraStatusLabels = { ...statusLabels, rejected: 'Rejected', escalated: 'Escalated' };

/** Assigned components use the same delivery dates and month topics as Training Plan. */
export default function MonthlySubmissionPage() {
  const { kind: routeKind, id: routeId } = useParams<{ kind?: string; id?: string }>();
  const { kind, id } = useResolvedLearner(routeKind, routeId);
  // Assignment rows only; staff case-file previews keep session.detail().
  const { real, loading, loadError, refresh, includesDetails } = useMonthlySubmission(kind, id);
  // Only this page scopes dates to its assignments; staff case-file sessions keep their read.
  const plan = useMonthlyAssignmentPlan(kind, id, { scopedDates: true });
  const extras = useExtraActivities(kind, id);
  const history = useHistoricalAssignments(kind, id);
  const [params, setParams] = useSearchParams();
  const nav = roleNavMap.learner;
  const today = assignmentToday();
  const datesUnavailable = plan.errors.includes('Assignment dates could not be loaded.');
  const groups = useMemo(() => {
    const months = (real ? groupMonthlyAssignments(real, plan.metadata, plan.contract, plan.statuses, plan.submissionCounts) : [])
      .map(month => ({ ...month, historicalAssignments: [] as HistoricalAssignment[] }));
    for (const assignment of history.rows) {
      const month = assignmentMonth(assignment);
      let group = months.find(item => item.month === month);
      if (!group) {
        group = { month, label: monthName(month), topics: [], planAssignments: [], assignments: [], submitted: 0, historicalAssignments: [] };
        months.push(group);
      }
      group.historicalAssignments.push(assignment);
    }
    for (const activity of extras.activities) {
      if (activity.status === 'draft' || !/^\d{4}-\d{2}$/.test(activity.month) || months.some(item => item.month === activity.month)) continue;
      months.push({ month: activity.month, label: monthName(activity.month), topics: [], planAssignments: [], assignments: [], submitted: 0, historicalAssignments: [] });
    }
    return months.sort((a, b) => a.month && b.month ? a.month.localeCompare(b.month) : a.month ? -1 : b.month ? 1 : 0);
  }, [real, plan.metadata, plan.contract, plan.statuses, plan.submissionCounts, extras.activities, history.rows]);
  const selectionKey = `monthly-assignment-selection:${kind}:${id}`;
  let savedSelection: { month?: string; assignment?: string } | null = null;
  try { savedSelection = JSON.parse(sessionStorage.getItem(selectionKey) || 'null'); } catch { /* Storage may be unavailable. */ }
  const linkedId = params.get('assignment');
  // A link that names only the work, such as a feedback notification, opens the month holding it.
  const linkedMonth = linkedId ? groups.find(item => item.assignments.some(row => row.id === linkedId))?.month
    ?? extras.activities.find(activity => activity.activityId === linkedId)?.month : undefined;
  const requestedMonth = params.get('month') ?? linkedMonth ?? savedSelection?.month;
  const group = groups.find(item => item.month === requestedMonth)
    || (datesUnavailable ? groups.find(item => !item.month) : undefined) || defaultAssignmentMonth(groups);
  const view = params.get('view') === 'extras' ? 'extras' : params.get('view') === 'overdue' ? 'overdue' : 'month';
  const submittedExtras = extras.activities.filter(activity => activity.status !== 'draft' && activity.month === group?.month);
  const acceptedExtras = submittedExtras.filter(activity => activity.status === 'accepted');
  const visibleAssignments = view === 'overdue'
    ? groups.flatMap(item => item.assignments.filter(assignment => isOverdueAssignment(assignment, today)).map(row => ({ row, sourceGroup: item })))
    : view === 'extras' ? [] : group?.assignments.map(row => ({ row, sourceGroup: group })) || [];
  const visibleExtras = view === 'extras' ? submittedExtras : view === 'month' ? acceptedExtras : [];
  const visibleHistorical = view === 'month' ? group?.historicalAssignments || [] : [];
  const requestedAssignment = params.get('assignment')
    ?? (view === 'month' && savedSelection?.month === group?.month ? savedSelection?.assignment : undefined);
  const requestedNative = visibleAssignments.find(item => item.row.id === requestedAssignment);
  const requestedHistorical = visibleHistorical.find(item => item.activityId === requestedAssignment);
  const selectedExtra = visibleExtras.find(item => item.activityId === requestedAssignment)
    || (!requestedNative && !requestedHistorical && !visibleAssignments.length && !visibleHistorical.length ? visibleExtras[0] : undefined);
  const selectedHistorical = selectedExtra || requestedNative ? undefined
    : requestedHistorical || (!visibleAssignments.length ? visibleHistorical[0] : undefined);
  const selectedAssignment = selectedExtra || selectedHistorical ? undefined : requestedNative
    || visibleAssignments.find(item => !item.row.submitted) || visibleAssignments[0];
  const assignment = selectedAssignment?.row;
  const assignmentGroup = selectedAssignment?.sourceGroup;
  const rememberSelection = (month: string, assignmentId?: string) => {
    try {
      sessionStorage.setItem(selectionKey, JSON.stringify({ month, assignment: assignmentId }));
    } catch { /* URL selection still works without storage. */ }
  };
  const filterByView = (nextView: 'month' | 'overdue' | 'extras') => {
    setParams(current => {
      const next = new URLSearchParams(current);
      if (nextView !== 'month') next.set('view', nextView); else next.delete('view');
      next.delete('status');
      next.delete('assignment');
      return next;
    }, { replace: true });
  };
  const select = (month: string, assignmentId?: string) => {
    // Save the explicit choice before navigation, including an immediate leave.
    // Defaults are derived above; a background effect must not navigate over it.
    if (view !== 'extras') rememberSelection(month, assignmentId);
    setParams(current => {
      const next = new URLSearchParams(current);
      next.set('month', month);
      if (view !== 'extras') next.delete('view');
      next.delete('status');
      if (assignmentId) next.set('assignment', assignmentId); else next.delete('assignment');
      return next;
    }, { replace: true });
  };
  const selectOverdueAssignment = (assignmentId: string) => {
    setParams(current => {
      const next = new URLSearchParams(current);
      next.set('assignment', assignmentId);
      return next;
    }, { replace: true });
  };
  const busy = loading || plan.loading;
  return <WorkspaceShell role="learner" roleLabel={nav.label} navItems={nav.items} workspaceLabel={nav.workspaceLabel}
    pageTitle="Monthly submission" pageSubtitle="Your assignment, evidence and coaching preparation" userName={real?.name || 'Learner'} userRole="Learner">
    <main className={`page-container ${styles.page}`}>
      <header className={styles.pageHeader}><div><h1>Monthly submission</h1>
        <p>Your monthly assignments and previous Aptem submissions. Review your work, files and feedback or arrange support.</p></div>
        {!busy && groups.length > 0 && <span className={styles.total}><FileText size={16} aria-hidden="true" />{groups.reduce((total, item) => total + item.assignments.length + item.historicalAssignments.length, 0)} assignments</span>}
      </header>
      {busy ? <div className={styles.loading} ><LoadingSkeleton label="Loading your monthly assignments…" variant="rows" /></div>
        : <>
          {loadError && <div role="alert" className={styles.error}><p>{loadError}</p><button type="button" onClick={refresh}>Retry assignments</button></div>}
          {plan.errors.length > 0 && <div role="alert" className={styles.error}>{plan.errors.map(error => <p key={error}>{error}</p>)}<button type="button" onClick={plan.retry}>Retry plan details</button></div>}
          {extras.error && <div role="alert" className={styles.error}><p>{extras.error}</p><button type="button" onClick={extras.refresh}>Retry extra activities</button></div>}
          {history.loading && <LoadingSkeleton label="Loading previous assignments…" variant="text" />}
          {history.error && <div role="alert" className={styles.error}><p>{history.error}</p><button type="button" onClick={history.retry}>Retry previous assignments</button></div>}
          {group && kind && id ? <>
            <section className={styles.monthSelector} aria-label="Selected submission month">
              <div className={styles.monthSummary}>
                <p className={styles.eyebrow}>Monthly submission</p>
                <h2><CalendarDays size={22} aria-hidden="true" />{monthName(group.month)}</h2>
                {group.label !== monthName(group.month) && <p>{group.label}</p>}
                {group.topics.some(topic => !group.planAssignments.includes(topic)) && <p>{group.topics.filter(topic => !group.planAssignments.includes(topic)).join(' · ')}</p>}
                {group.planAssignments.length > 0 && <p className={styles.planAssignment}>
                  Assignment in your training plan: <strong>{group.planAssignments.join(' · ')}</strong>
                </p>}
                {group.assignments.length > 0 && <p>{group.assignments.length} assignment{group.assignments.length === 1 ? '' : 's'} · {group.submitted} submitted</p>}
                {group.historicalAssignments.length > 0 && <p>{group.historicalAssignments.length} previous Aptem submission{group.historicalAssignments.length === 1 ? '' : 's'}</p>}
              </div>
              <span className={styles.monthArt} aria-hidden="true"><img src="/assets/monthly-submission-calendar.png" alt="" /></span>
              <div className={styles.monthControls}><label className={styles.monthSelectLabel}>Choose month
                <select value={group.month} onChange={event => select(event.target.value)}>
                  {groups.map(item => <option key={item.month} value={item.month}>
                    {monthName(item.month)}{item.label !== monthName(item.month) ? ` — ${item.label}` : ''}
                  </option>)}
                </select>
              </label><div><Link className={`${styles.primary} ${styles.extraActivityButton}`} to={`/learner/monthly-submission/${kind}/${id}/extra-activities`}>+ Extra activities</Link><ExtraActivityInfo /></div></div>
            </section>
            <div className={styles.assignmentWorkspace}>
            <div className={styles.assignmentDetail}>
            {assignment && assignmentGroup && <AssignmentDetailsCard assignment={assignment} group={assignmentGroup} kind={kind} learnerId={id} loadDetails={!includesDetails} />}
            {selectedHistorical && <HistoricalAssignmentDetails assignment={selectedHistorical} kind={kind} learnerId={id} month={group.month} />}
            {selectedExtra && <section className={`${styles.hero} ${styles.extraDetails}`} aria-label="Extra activity details">
              <header className={styles.heroHeader}>
                <div className={styles.heroHeading}><span className={styles.heroIcon}><FileText size={24} aria-hidden="true" /></span>
                  <div><p className={styles.eyebrow}>Your extra activity · {monthName(group.month)}</p><h2>{selectedExtra.title}</h2></div></div>
                <span className={styles.status} data-status={selectedExtra.status}>
                  {selectedExtra.status === 'accepted' && <CheckCircle2 size={15} aria-hidden="true" />}
                  {extraStatusLabels[selectedExtra.status] || selectedExtra.status.replaceAll('_', ' ')}
                </span>
              </header>
              <div className={styles.extraDetailsBody}>
                <div className={styles.extraDetailsContent}>
                  <details key={selectedExtra.activityId} className={styles.extraAnswer}>
                    <summary>View submitted activity</summary><div className={styles.extraProse}>{selectedExtra.answer}</div>
                  </details>
                  {selectedExtra.coachFeedback && <section className={styles.extraFeedback} aria-label="Coach feedback">
                    <h3><CheckCircle2 size={19} aria-hidden="true" />Coach feedback</h3><FeedbackUpdatedLabel at={selectedExtra.feedbackUpdatedAt} /><FormattedFeedback value={selectedExtra.coachFeedback} className={styles.extraProse} />
                  </section>}
                </div>
                <aside className={styles.extraMetadata} aria-label="Extra activity information">
                  <h3>Submission details</h3><dl>
                    {selectedExtra.addedBy && <div><dt>Added by coach</dt><dd>{selectedExtra.addedBy}</dd></div>}
                    <div><dt>Submitted</dt><dd>{selectedExtra.submittedAt ? new Date(selectedExtra.submittedAt).toLocaleString('en-GB', { timeZone: 'Europe/London' }) + ' (UK time)' : 'Date unavailable'}</dd></div>
                    {selectedExtra.hours && <div><dt>Hours claimed</dt><dd>{selectedExtra.hours} {Number(selectedExtra.hours) === 1 ? 'hour' : 'hours'}</dd></div>}
                    {selectedExtra.ksbs.length > 0 && <div><dt>KSBs claimed</dt><dd className={styles.extraKsbTags}>{selectedExtra.ksbs.map((code, index) => <span key={`${code}:${index}`}>{code}</span>)}</dd></div>}
                  </dl>
                </aside>
              </div>
            </section>}
            </div>
            <section className={styles.assignmentSection} aria-label={view === 'extras' ? `Extra activities for ${group.label}` : view === 'overdue' ? 'Overdue assignments' : `Assignments for ${group.label}`}>
              <div className={styles.filterToolbar}>
                <div className={styles.statusFilters} role="group" aria-label="Filter submissions">
                  {(['month', 'overdue', 'extras'] as const).map(option => <button key={option} type="button"
                    aria-pressed={view === option} onClick={() => filterByView(option)}>
                    {option === 'extras' ? 'Extra activities' : option === 'month' ? 'This month' : 'Overdue'}
                  </button>)}
                </div>
                <span className={styles.assignmentCount}>{view === 'extras' ? (extras.loading ? <LoadingSkeleton label="Loading extra activities…" variant="text" /> : extras.error ? 'Extra activities unavailable' : `${visibleExtras.length} extra ${visibleExtras.length === 1 ? 'activity' : 'activities'} submitted`) : view === 'overdue' ? `${visibleAssignments.length} overdue assignments` : `${visibleAssignments.length + visibleHistorical.length} of ${group.assignments.length + group.historicalAssignments.length} assignments${acceptedExtras.length > 0 ? ` · ${visibleExtras.length} of ${acceptedExtras.length} extra activities` : ''}`}</span>
              </div>
              {view === 'month' && !group.month && group.assignments.length > 0 && <p className={styles.unscheduled}>These assignments do not have a confirmed Training Plan date yet.</p>}
              {view === 'extras' && extras.loading && <p ><LoadingSkeleton label="Loading extra activities…" variant="rows" /></p>}
              {!visibleAssignments.length && !visibleHistorical.length && !visibleExtras.length && !(view === 'month' && (history.loading || history.error)) && !(view === 'extras' && (extras.loading || extras.error)) && <p className={styles.filterEmpty} role="status">{view === 'extras' ? 'No extra activities submitted this month.' : view === 'overdue' ? 'No overdue assignments with a confirmed due date.' : 'No assignments for this month. Choose another month or check Overdue.'}</p>}
              <div className={styles.assignmentGrid}>{visibleAssignments.map(({ row, sourceGroup }) => <button type="button" key={row.id}
                className={styles.assignment} aria-pressed={row.id === assignment?.id} onClick={() => view === 'overdue' ? selectOverdueAssignment(row.id) : select(sourceGroup.month, row.id)}>
                <span className={styles.assignmentTop}><span className={styles.assignmentIcon}><FileText size={19} aria-hidden="true" /></span>
                  <span className={styles.status} data-status={row.status}>{statusLabels[row.status] || row.status.replaceAll('_', ' ') || 'Status unavailable'}</span></span>
                <strong>{row.title}</strong><span className={styles.assignmentTopic}>{[view === 'overdue' ? monthName(sourceGroup.month) : '', row.module, row.week].filter(Boolean).join(' · ')}</span>
                {row.submissionCount !== undefined && <span>{row.submissionCount} submission{row.submissionCount === 1 ? '' : 's'}</span>}
                <span className={styles.assignmentBottom}><span>{row.expectedOtjh != null ? `${row.expectedOtjh} OTJ hours` : 'Hours not specified'}</span>
                  <span>{row.id === assignment?.id ? <><CheckCircle2 size={15} aria-hidden="true" />Selected</> : <>View details<ArrowUpRight size={15} aria-hidden="true" /></>}</span></span>
              </button>)}{visibleHistorical.map(row => <button type="button" key={row.activityId}
                className={styles.assignment} aria-pressed={row.activityId === selectedHistorical?.activityId} onClick={() => select(group.month, row.activityId)}>
                <span className={styles.assignmentTop}><span className={styles.assignmentIcon}><FileText size={19} aria-hidden="true" /></span>
                  <span className={styles.status} data-status={row.status}>{statusLabels[row.status] || row.status.replaceAll('_', ' ') || 'Status unavailable'}</span></span>
                <strong>{row.title || 'Previous assignment'}</strong><span className={styles.assignmentTopic}>{row.moduleTitle}</span>
                <span className={styles.assignmentBottom}><span>Submitted in Aptem</span>
                  <span>{row.activityId === selectedHistorical?.activityId ? <><CheckCircle2 size={15} aria-hidden="true" />Selected</> : <>View details<ArrowUpRight size={15} aria-hidden="true" /></>}</span></span>
              </button>)}{visibleExtras.map(activity => <button type="button" key={activity.activityId}
                className={styles.assignment} aria-pressed={activity.activityId === selectedExtra?.activityId} onClick={() => select(group.month, activity.activityId)}>
                <span className={styles.assignmentTop}><span className={styles.assignmentIcon}><FileText size={19} aria-hidden="true" /></span>
                  <span className={styles.status} data-status={activity.status}>{extraStatusLabels[activity.status] || activity.status.replaceAll('_', ' ')}</span></span>
                <strong>Extra Activity · {activity.title}</strong><span className={styles.assignmentTopic}>{monthName(activity.month)}</span>
                <span className={styles.assignmentBottom}><span>{activity.hours ? `${activity.hours} hours claimed` : 'Hours not specified'}</span>
                  <span>{activity.activityId === selectedExtra?.activityId ? <><CheckCircle2 size={15} aria-hidden="true" />Selected</> : <>View details<ArrowUpRight size={15} aria-hidden="true" /></>}</span></span>
              </button>)}</div>
            </section>
            </div>
          </> : !history.loading && !history.error && !loadError && <div className={styles.empty}><FileText size={28} aria-hidden="true" /><h2>No assignments yet</h2><p>Your assigned monthly work and previous submissions will appear here.</p></div>}
        </>}
    </main>
  </WorkspaceShell>;
}
