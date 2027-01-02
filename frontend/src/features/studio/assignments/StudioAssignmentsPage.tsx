import { GuidanceScreenRegistration } from '../ai/GuidanceProvider';
import { StudioLoading } from '../shared/StudioLoading';
import { lazy, Suspense } from 'react';
import { ArrowLeft } from 'lucide-react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { AssignmentDetailsCard } from '@/pages/learner/monthly-submission/AssignmentDetailsCard';
import { assignmentToday, groupMonthlyAssignments, monthName } from '@/pages/learner/monthly-submission/model';
import { useMonthlySubmission } from '@/pages/learner/monthly-submission/useMonthlySubmission';
import { useStudioIdentity, type StudioLearnerIdentity } from '../learning/useStudioLearning';
import { studioBasePath, studioSelectedWeek, studioWeekHref } from '../learning/model';
import { useReferenceStudio } from '../lovable/context';
import { useStudioAssignmentPlan } from './useStudioAssignmentPlan';
import styles from './studioAssignments.module.css';
import { useStudioModuleId } from '@/features/learning-view/StudioEligibilityContext';

const AssignmentExperience = lazy(() => import('@/pages/learner/video-watch/page'));

/** Current-month entry using the same assignment dates, grouping and engine as Tab View. */
export default function StudioAssignmentsPage() {
  const identity = useStudioIdentity();
  const { auth } = useAuth();
  const { componentId } = useParams<{ componentId?: string }>();
  const { weekly } = useReferenceStudio();
  const selectedWeek = studioSelectedWeek(weekly.real);
  if (!identity) return <p role="alert">We could not verify the learner linked to this account.</p>;
  return <div className={styles.assignments} data-studio-assignment>
    {!componentId && <nav aria-label="Assignment navigation" className="mb-4">
      <Link to={selectedWeek ? studioWeekHref(selectedWeek) : studioBasePath()} aria-label="Back to Week" className="studio-reading-back">
        <ArrowLeft size={16} aria-hidden="true" /><span>Back to Week</span>
      </Link>
    </nav>}
    <MonthlyAssignment key={`${auth.account?.id}:${auth.account?.role}:${identity.kind}:${identity.id}`} identity={identity} />
  </div>;
}

function MonthlyAssignment({ identity }: { identity: StudioLearnerIdentity }) {
  const moduleId = useStudioModuleId();
  const { auth } = useAuth();
  const { componentId } = useParams<{ componentId?: string }>();
  const [params, setParams] = useSearchParams();
  const source = useMonthlySubmission(identity?.kind, identity?.id);
  const plan = useStudioAssignmentPlan(identity.kind, identity.id);
  const month = assignmentToday().slice(0, 7);
  const base = `${studioBasePath()}/assignments`;
  const isOwner = auth.account?.role === 'learner' && auth.account.subjectType === 'learner'
    && String(auth.account.subjectId) === identity?.id;
  const retry = () => { source.refresh(); plan.retry(); };

  if (source.loadError || plan.errors.length) return <div role="alert">
    <GuidanceScreenRegistration workflow="assignment" page="Monthly Submission" step="Assignment could not load" state="blocked" priority={10} next="assignment-retry" errors={['The authorized assignment list could not load.']} actions={[{target:'assignment-retry',label:'Retry assignment',instruction:'Use Retry assignment to reload the existing sources before continuing.'}]} />
    <p>{source.loadError || plan.errors.join(' ')}</p><button type="button" data-studio-guide="assignment-retry" onClick={retry}>Retry assignment</button>
  </div>;
  if (source.loading || plan.loading) return <StudioLoading label="Loading your monthly assignment…" />;
  const scoped = source.real && moduleId ? { ...source.real,
    components: source.real.components.filter(row => row.moduleId === moduleId) } : null;
  const group = scoped ? groupMonthlyAssignments(scoped, plan.metadata, null, plan.statuses, plan.submissionCounts)
    .find(item => item.month === month) : undefined;
  const requested = componentId || params.get('assignment');
  const assignment = requested ? group?.assignments.find(item => item.id === requested)
    : group?.assignments.find(item => !item.submitted) || group?.assignments[0];
  if (!group || !assignment) return <section className="space-y-3" aria-label="Monthly assignment">
    <GuidanceScreenRegistration workflow="assignment" page="Monthly Submission" step="No available assignment" state="blocked" priority={10} next={requested ? 'assignment-current-month' : undefined} errors={['No assignment is available in this current-month selection.']} actions={[{target:'assignment-current-month',label:'Back to current month',instruction:'Return to the current month to see your available assignments.'}]} />
    <h1 className="text-xl font-semibold">Assignments · {monthName(month)}</h1>
    <p>{requested ? 'This assignment is not available in your current reporting month.' : 'No assignment is available for your current reporting month.'}</p>
    {requested && <Link data-studio-guide="assignment-current-month" to={base}>Back to current month</Link>}
  </section>;

  return <section className="min-w-0 space-y-5" aria-label="Monthly assignment">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-xl font-semibold">Assignments · {monthName(month)}</h1>
      {componentId ? <Link to={`${base}?assignment=${encodeURIComponent(assignment.id)}`}>Back to assignment brief</Link>
        : group.assignments.length > 1 && <label className="flex items-center gap-2 text-sm">Assigned task
          <select aria-label="Assigned task this month" className="max-w-full rounded-lg border p-2" value={assignment.id}
            onChange={event => setParams({ assignment: event.target.value })}>
            {group.assignments.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
          </select>
        </label>}
    </header>
    {componentId ? <Suspense fallback={<StudioLoading label="Loading assignment workspace…" />}>
      <AssignmentExperience key={`${identity.kind}:${identity.id}:${assignment.id}`} studio={{ ...identity, componentId: assignment.id, readOnly: !isOwner, backHref: base }} />
    </Suspense> : <AssignmentDetailsCard key={`${identity.kind}:${identity.id}:${assignment.id}`} assignment={assignment} group={group}
      kind={identity.kind} learnerId={identity.id} loadDetails={!source.includesDetails} readOnly={!isOwner}
      navigation={{ assignmentHref: `${base}/${encodeURIComponent(assignment.id)}?month=${month}`, calendarHref: `${studioBasePath()}/calendar` }} />}
  </section>;
}
