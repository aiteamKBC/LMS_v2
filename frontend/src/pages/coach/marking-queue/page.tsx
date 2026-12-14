import { useNavigate, useSearchParams } from 'react-router-dom';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { useCoachIdentity } from '@/hooks/useCoachIdentity';
import { roleNavMap } from '@/mocks/navigation';
import { Pagination } from '@/components/ui/Pagination';
import { markingKind } from '@/lib/markingKind';
import styles from './markingQueue.module.css';
import { useMarkingQueue } from '@/features/coach/marking/hooks/useMarkingQueue';
import { markingActivityLabel, markingStatusLabel, markingSubmissionPreview } from '@/features/coach/marking/selectors/markingSelectors';
import type { MarkingQueueFilter, MarkingQueueKind } from '@/features/coach/marking/types/marking.types';
import { markingSelection } from '@/features/coach/marking/markingSelection';

const coachNav = roleNavMap.coach;
const FILTERS: Array<{ value: MarkingQueueFilter; label: string }> = [
  { value: 'all', label: 'All' },
  { value: 'pending', label: 'Pending' },
  { value: 'overdue', label: 'Overdue' },
  { value: 'accepted', label: 'Accepted' },
  { value: 'referred', label: 'Referred' },
];

export default function CoachMarkingQueue() {
  const [searchParams, setSearchParams] = useSearchParams();
  const personal = searchParams.get('scope') === 'personal';
  const { kind, learnerId, query: scopeQuery } = markingSelection(searchParams, personal);
  const navigate = useNavigate();
  const coach = useCoachIdentity();
  const filter = FILTERS.find(option => option.value === searchParams.get('status'))?.value ?? 'pending';
  const requestedPage = Number(searchParams.get('page') || 1);
  const page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
  const setSelection = (key: 'kind' | 'status' | 'page', value: string) => {
    const next = new URLSearchParams(searchParams);
    next.set(key, value);
    if (key !== 'page') next.delete('page');
    setSearchParams(next, { replace: true });
  };
  const queue = useMarkingQueue({ scope: personal ? 'personal' : 'official', status: filter, kind, learnerId, page }, coach.isInitialized && Boolean(coach.email));
  const { items, summary, pagination, refresh: loadQueue } = queue;
  const loading = coach.isInitialized && !coach.email ? false : (!coach.isInitialized || queue.loading);
  const error = coach.isInitialized && !coach.email ? 'Coach access is required to load the marking queue.' : queue.error;

  const filterCounts: Record<MarkingQueueFilter, number> = {
    all: summary.totalItems,
    pending: summary.pendingItems,
    overdue: summary.overdueItems,
    accepted: summary.acceptedItems,
    referred: summary.referredItems,
  };

  return (
    <WorkspaceShell
      role="coach"
      roleLabel={coachNav.label}
      navItems={coachNav.items}
      workspaceLabel={coachNav.workspaceLabel}
      pageTitle="Marking"
      pageSubtitle="Review learner submissions and record your judgement"
      userName={coach.name}
      userRole="Progress Coach"
    >
      <div className={styles.page}>
        <header className={styles.hero}>
          <p className={styles.eyebrow}>Marking queue</p>
          <div className={styles.heroRow}>
            <div>
              <h1>Submissions</h1>
              <p>AI drafts support your review. Your professional judgement is the final decision.</p>
            </div>
          </div>
        </header>

        <section className={styles.controls} aria-label="Marking queue filters">
          {!personal && <div className={styles.kindTabs} role="group" aria-label="Submission type">
            {([
              ['all', 'All types'], ['assignment', 'Assignments'], ['reflection', 'Reflections'],
            ] as Array<[MarkingQueueKind, string]>).map(([value, label]) => (
              <button key={value} type="button" aria-pressed={kind === value} onClick={() => setSelection('kind', value)}>
                {label}
              </button>
            ))}
          </div>}
          <div className={styles.statusTabs} role="group" aria-label="Submission status">
            {FILTERS.map(option => (
              <button key={option.value} type="button" aria-pressed={filter === option.value} onClick={() => setSelection('status', option.value)}>
                {option.label} <span>{loading || error ? '—' : filterCounts[option.value]}</span>
              </button>
            ))}
            <button type="button" className={styles.refresh} onClick={() => void loadQueue()} aria-label="Refresh marking queue">
              <i className="ri-refresh-line" aria-hidden="true" />
            </button>
          </div>
        </section>

        {loading ? (
          <div className={styles.cardList} aria-label="Loading submissions">
            {[0, 1, 2].map(value => <div className={styles.skeleton} key={value} />)}
          </div>
        ) : error ? (
          <div className={styles.state} role="alert">
            <i className="ri-error-warning-line" aria-hidden="true" />
            <h2>Unable to load the marking queue</h2>
            <p>{error}</p>
            <button type="button" onClick={() => void loadQueue()}>Try again</button>
          </div>
        ) : items.length === 0 ? (
          <div className={styles.state}>
            <i className="ri-checkbox-circle-line" aria-hidden="true" />
            <h2>No submissions in this view</h2>
            <p>Change the type or status filter to see other marking work.</p>
          </div>
        ) : (
          <div className={styles.cardList}>
            {items.map(item => (
              <article className={styles.submissionCard} key={item.id}>
                <div className={styles.cardTop}>
                  <div className={styles.cardContent}>
                    <div className={styles.tags}>
                      <span className={styles.typeTag}>{markingActivityLabel(item, markingKind(item.activityType))}</span>
                      {item.ksbCodes.slice(0, 4).map(code => <span className={styles.ksbTag} key={code}>{code}</span>)}
                      <span className={styles.statusTag} data-status={item.isOverdue ? 'overdue' : item.status}>
                        {markingStatusLabel(item.status, item.isOverdue)}
                      </span>
                    </div>
                    <h2>{item.activityTitle || item.activityType}</h2>
                    <p className={styles.meta}>
                      <span>{item.learner}</span>{item.programme ? ` · ${item.programme}` : ''}{` · Submitted ${item.submittedDisplay}`}
                    </p>
                  </div>
                  <div className={styles.cardActions}>
                    <span className={styles.quality} title="Learner submission quality score">
                      <i className="ri-sparkling-line" aria-hidden="true" /> Quality {item.qualityScore}%
                    </span>
                    <button type="button" onClick={() => navigate(`/coach/marking-queue/${item.id}${scopeQuery}`)}>
                      {item.reviewedBy ? 'Review' : 'View'}
                      <i className="ri-arrow-right-line" aria-hidden="true" />
                    </button>
                  </div>
                </div>
                <div className={styles.preview}>
                  <strong>Submission preview:</strong> {markingSubmissionPreview(item)}
                </div>
              </article>
            ))}
          </div>
        )}

        {pagination.totalPages > 1 && !loading && !error && (
          <div className={styles.pagination}>
            <Pagination
              page={pagination.page}
              totalPages={pagination.totalPages}
              total={pagination.totalItems}
              pageSize={pagination.pageSize}
              noun="submissions"
              onPageChange={value => setSelection('page', String(value))}
            />
          </div>
        )}
      </div>
    </WorkspaceShell>
  );
}
