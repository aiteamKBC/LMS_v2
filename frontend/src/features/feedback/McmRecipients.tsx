import { type ReactNode, useEffect, useId, useState } from 'react';
import { feedbackApi, type FeedbackCoachRecipients } from '@/api/feedback';
import { AppIcon } from '@/components/feature/AppIcon';
import { positiveId, useFeedbackNavigation } from './useFeedbackNavigation';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import styles from './McmRecipients.module.css';
import { DailyReviewAssignments } from './McmDailyAssignments';
import { AssignmentEmailStatus } from './AssignmentEmailStatus';
import { ReviewResponseStatus } from './ReviewResponseStatus';

const plural = (value: number, noun: string) => `${value} ${noun}${value === 1 ? '' : 's'}`;
const reviewDate = (value: string | null) => value ? new Intl.DateTimeFormat('en-GB', {
  day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/London',
}).format(new Date(value)) : 'Date not recorded';

type ReviewFormType = 'post_mcm_review' | 'post_progress_review' | 'post_progress_review_employer';

export function McmRecipients({ formId, children }: { formId: number; children?: ReactNode }) {
  return <ReviewRecipients formId={formId} formType="post_mcm_review">{children}</ReviewRecipients>;
}

export function ReviewRecipients({ formId, formType, children }: { formId: number; formType: ReviewFormType; children?: ReactNode }) {
  const { params, change } = useFeedbackNavigation();
  const isMcm = formType === 'post_mcm_review';
  const employer = formType === 'post_progress_review_employer';
  const viewKey = isMcm ? 'mcm' : 'reviewView';
  const requested = params.get(viewKey);
  // Old links to a particular review or page still open that exact list.
  const linkedList = !requested && (params.get('source')?.startsWith('review:') || params.has('recipientPage'));
  const view = requested === 'day' ? 'day' : employer && (requested === 'list' || linkedList) ? 'list' : 'coach';
  const setView = (value: 'coach' | 'day' | 'list') => {
    if (value !== view) change({ [viewKey]: value, ...(employer ? { recipientPage: null } : {}) }, { replace: true });
  };
  const label = isMcm ? 'MCM' : employer ? 'Line manager' : 'Progress Review';
  const fallbackTitle = isMcm ? 'Monthly coaching review' : 'Progress Review';
  return <div className={styles.root} data-employer={employer}>
    <div className={styles.viewSwitch} role="group" aria-label={`${label} assignment view`}>
      <button type="button" aria-pressed={view === 'coach'} onClick={() => setView('coach')}>By coach</button>
      <button type="button" aria-pressed={view === 'day'} onClick={() => setView('day')}>Daily assignments</button>
      {employer && <button type="button" aria-pressed={view === 'list'} onClick={() => setView('list')}>All assignments</button>}
    </div>
    {view === 'coach' && <CoachRecipients formId={formId} label={label} fallbackTitle={fallbackTitle} employer={employer} />}
    {view === 'day' && <DailyReviewAssignments formId={formId} label={label} fallbackTitle={fallbackTitle} employer={employer} />}
    {view === 'list' && children}
  </div>;
}

function CoachRecipients({ formId, label, fallbackTitle, employer }: { formId: number; label: string; fallbackTitle: string; employer: boolean }) {
  const prefix = useId();
  const { params, privateFilters, change } = useFeedbackNavigation();
  const search = privateFilters.coachSearch || '';
  const coach = privateFilters.coachKey || '';
  const remainingLabel = employer ? 'remaining' : 'awaiting response';
  const page = positiveId(params.get('coachPage')) ?? 1;
  const setPage = (value: number) => change({ coachPage: value }, { replace: true });
  const [revision, setRevision] = useState(0);
  const [data, setData] = useState<FeedbackCoachRecipients | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setLoading(true); setError('');
    const timer = setTimeout(() => {
      feedbackApi.recipientsByCoach(formId, search, coach, page).then(result => {
        if (active) setData(result);
      }).catch(reason => {
        if (active) setError(reason instanceof Error ? reason.message : 'Could not load assignments.');
      }).finally(() => { if (active) setLoading(false); });
    }, search ? 250 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [formId, search, coach, page, revision]);

  return <section className={styles.root} aria-label={`${label} learners by current coach`}>
    <p className={styles.intro}>{employer
      ? 'Open a coach, then a learner to see the line manager and response status for each review. Counts reflect line manager responses only.'
      : 'Grouped by each learner’s current coach. Open a coach, then a learner to see their reviews.'}</p>
    <div className={styles.toolbar}>
      <label className={styles.search}><span>{employer ? 'Find a coach, learner or line manager' : 'Find a coach or learner'}</span><input type="search" value={search}
        placeholder={employer ? 'Search name, email, programme or review…' : 'Search name, email or programme…'} onChange={event => { change({ coachPage: null }, { replace: true, privateFilters: { coachSearch: event.target.value, coachKey: '' } }); setData(null); }} /></label>
      <button type="button" className={styles.refresh} disabled={loading} onClick={() => setRevision(value => value + 1)}>Refresh</button>
    </div>
    {error && <div role="alert" className={styles.error}>{error}<button type="button" onClick={() => setRevision(value => value + 1)}>Try again</button></div>}
    {loading && !data ? <LoadingSkeleton label="Loading coaches and learners…" variant="rows" /> : data && <>
      {!data.coaches.length && !error && <p role="status" className={styles.empty}>{search ? (employer ? 'No assignments match your search.' : 'No coaches or learners match your search.') : `No ${label} feedback assignments yet.`}</p>}
      <div className={styles.groups}>
        {data.coaches.map((group, index) => {
          const expanded = group.key === coach;
          const panelId = `${prefix}-coach-${index}`;
          return <div className={styles.group} key={group.key}>
            <button type="button" className={styles.coach} aria-expanded={expanded} aria-controls={expanded ? panelId : undefined}
              onClick={() => change({ coachPage: null }, { replace: true, privateFilters: { coachKey: expanded ? '' : group.key } })}>
              <span className={styles.avatar} aria-hidden="true"><AppIcon name="ri-user-star-line" /></span>
              <span className={styles.identity}><strong>{group.name}</strong><span>{group.email || (group.key === 'unlinked' ? 'Coach name recorded, but no linked email' : 'No current coach on the learner record')}</span></span>
              <span className={styles.counts}><span>{plural(group.learnerCount, 'student')} · {plural(group.reviewCount, 'review')}</span><span><b>{group.completedCount} completed</b> · {group.remainingCount} {remainingLabel}</span></span>
              <AppIcon className={styles.chevron} name={expanded ? 'ri-arrow-up-s-line' : 'ri-arrow-down-s-line'} />
            </button>
            {expanded && <div id={panelId} className={styles.learners} role="region" aria-label={`${group.name} learners`} aria-busy={loading}>
              {error ? null : loading || data.coachKey !== coach ? <LoadingSkeleton label="Loading this coach’s learners…" variant="rows" /> : <>
                <p className={styles.pageHint}>Showing {data.learners.length ? (data.page - 1) * data.pageSize + 1 : 0}–{Math.min(data.page * data.pageSize, group.learnerCount)} of {plural(group.learnerCount, 'student')} · All dates in UK time</p>
                {data.learners.map(learner => <details className={styles.learner} key={`${search}-${coach}-${data.page}-${learner.learnerId}`}>
                  <summary>
                    <span className={styles.identity}><strong>{learner.learnerName}</strong><span>{learner.programme || 'Programme not recorded'}</span>{learner.email && <span>{learner.email}</span>}{group.key === 'unlinked' && <span>Coach: {learner.coachName}</span>}</span>
                    <span className={styles.counts}><span>{plural(learner.reviewCount, 'review')}</span><span>{learner.completedCount} completed · {learner.remainingCount} {remainingLabel}</span></span>
                    <AppIcon className={styles.chevron} name="ri-arrow-down-s-line" />
                  </summary>
                  <ul className={styles.reviews} aria-label={`${learner.learnerName} reviews`}>
                    {learner.reviews.map(review => <li key={review.key}>
                      <div className={styles.identity}>
                        <strong>{review.sourceTitle || fallbackTitle}</strong>
                        <span>Review completed: {reviewDate(review.sourceStartsAt)}</span>
                        <span>Feedback assigned: {reviewDate(review.assignedAt)} · Form v{review.formVersion}</span>
                      </div>
                      {employer && <div className={styles.manager}>
                        <span className="text-[11px] font-semibold">Line manager</span>
                        <b>{review.learnerName || 'Employer awaiting link'}</b>
                        <span>{review.email || 'No email recorded'}</span>
                      </div>}
                      <div>
                        {employer && <span className="mb-1 block text-[11px] font-semibold">Response</span>}
                        <ReviewResponseStatus review={review} />
                      </div>
                      <div>
                        <span className="mb-1 block text-[11px] font-semibold">Email status</span>
                        <AssignmentEmailStatus email={review.assignmentEmail} />
                      </div>
                    </li>)}
                  </ul>
                </details>)}
                {data.pages > 1 && <nav aria-label="Learner pages" className={styles.pagination}>
                  <button type="button" disabled={data.page <= 1} onClick={() => setPage(data.page - 1)}>Previous</button><span>Page {data.page} of {data.pages}</span><button type="button" disabled={data.page >= data.pages} onClick={() => setPage(data.page + 1)}>Next</button>
                </nav>}
              </>}
            </div>}
          </div>;
        })}
      </div>
    </>}
  </section>;
}
