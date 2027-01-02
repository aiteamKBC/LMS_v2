// ============================================================================
// Group checks — enrolment workspace
//
// Learners whose saved group could not be matched to a curriculum group. They
// stay in their previous group until staff fix it here, on the learner's record
// or in Curriculum; the row goes away by itself once the group matches.
// ============================================================================
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { fetchGroupChecks, groupCheckMessage, groupCheckPosition, retryGroupCheck, type GroupCheck } from '@/api/groupChecks';
import { useToast } from '@/hooks/useToast';
import { DataPanel } from '@/pages/admin/_shared/AdminPage';
import { EnrolmentPage } from '../presentation/EnrolmentPage';
import styles from '../first-sessions/sessions.module.css';

export default function GroupChecksPage() {
  const toast = useToast();
  const [checks, setChecks] = useState<GroupCheck[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [retrying, setRetrying] = useState<number | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    fetchGroupChecks(controller.signal)
      .then(data => setChecks(data.results))
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load group checks.'); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [version]);

  const retry = async (check: GroupCheck) => {
    setRetrying(check.learnerId);
    try {
      const remaining = await retryGroupCheck(check.learnerId);
      setChecks(current => current.flatMap(item => item.learnerId !== check.learnerId ? [item] : remaining ? [remaining] : []));
      if (remaining) toast.warning('Still needs checking', groupCheckMessage(remaining));
      else toast.success('Group checked', `${check.learnerName}'s group assignment is valid.`);
    } catch (reason) {
      toast.error('Could not try again', reason instanceof Error ? reason.message : 'Unexpected error');
    } finally {
      setRetrying(null);
    }
  };

  return (
    <EnrolmentPage
      workspaceRole="compliance"
      title="Group checks"
      subtitle="Learners whose new group needs confirming"
      icon="ri-alert-line"
      heroTitle="Group checks"
      heroClassName={styles.hero}
      heroBlurb="Review missing or inactive groups and assignments that differ from the learner's programme or cohort. Correct the learner's record or Curriculum, then check again."
      directoryLayout
    >
      <DataPanel
        loading={loading}
        error={error}
        empty={checks.length === 0}
        emptyMessage="Every active learner's group is matched."
        emptyIcon="ri-check-line"
        onRetry={() => setVersion(value => value + 1)}
      >
        <ul aria-label="Learners to check" className="divide-y divide-foreground-200">
          {checks.map(check => (
            <li key={check.learnerId} className="flex flex-wrap items-center justify-between gap-3 p-4">
              <div className="min-w-0 flex-1 basis-72 text-sm text-foreground-700">
                <Link
                  to={`/users/${check.learnerId}${check.source === 'commercial' ? '?source=commercial' : ''}`}
                  className="font-semibold text-foreground-900 hover:text-primary-700 hover:underline"
                >
                  {check.learnerName || 'Unnamed learner'}
                </Link>
                <p className="text-xs text-foreground-500">{[check.learnerEmail, check.programme, check.cohort].filter(Boolean).join(' · ')}</p>
                <p className="mt-1.5">{groupCheckMessage(check)}</p>
                <p className="font-medium">{groupCheckPosition(check)}</p>
              </div>
              {check.reason !== 'no-group' && (
                <button
                  type="button"
                  disabled={retrying !== null}
                  onClick={() => void retry(check)}
                  aria-label={`Try matching ${check.learnerName || 'learner'} again`}
                  className="min-h-9 rounded-full border border-primary-300 px-4 text-xs font-semibold text-primary-700 hover:bg-primary-50 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {retrying === check.learnerId ? 'Trying…' : 'Try again'}
                </button>
              )}
            </li>
          ))}
        </ul>
      </DataPanel>
    </EnrolmentPage>
  );
}
