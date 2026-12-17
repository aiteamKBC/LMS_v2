import { useContext, useEffect, useState } from 'react';
import { readLearnerJson } from '@/api/learnerRead';
import { AuthContext } from '@/hooks/useAuth.helpers';

export type HistoricalAssignment = {
  id: string; activityId: string; title: string; moduleTitle: string; status: string;
  month: string | null; dateCompleted: string | null; submittedAt: string | null;
  submissionOrigin: string;
};

type State = { identity: string; rows: HistoricalAssignment[]; loading: boolean; error: string | null };

/** Read the same owned history as My Learning, only on opening a learner or retry. */
export function useHistoricalAssignments(kind?: string, id?: string) {
  const account = useContext(AuthContext)?.auth.account;
  const identity = id && (kind === 'commercial' || kind === 'apprenticeship')
    ? JSON.stringify([kind, id, account?.id, account?.role, account?.access, account?.subjectType, account?.subjectId, account?.learnerType]) : null;
  const [state, setState] = useState<State | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!identity || !kind || !id) return;
    const controller = new AbortController();
    setState({ identity, rows: [], loading: true, error: null });
    const query = new URLSearchParams({ learnerKind: kind, learnerId: id, view: 'assignments' });
    readLearnerJson<{ assignments: HistoricalAssignment[] }>(`/learner_api/reflection/submissions/?${query}`,
      { signal: controller.signal, revalidate: true })
      .then(data => {
        if (!Array.isArray(data.assignments)) throw new Error('Could not load previous assignments.');
        // Native assignments already come from the plan. One source evidence is one row.
        const rows = [...new Map(data.assignments
          .filter(row => row.activityId && ['imported_legacy', 'classified_legacy'].includes(row.submissionOrigin))
          .map(row => [row.activityId, row])).values()];
        if (!controller.signal.aborted) setState({ identity, rows, loading: false, error: null });
      })
      .catch(() => {
        if (!controller.signal.aborted) setState({ identity, rows: [], loading: false, error: 'Could not load previous assignments.' });
      });
    return () => controller.abort();
  }, [identity, kind, id, attempt]);
  const current = identity && state?.identity === identity ? state : null;
  return { rows: current?.rows || [], loading: Boolean(identity) && (current?.loading ?? true),
    error: current?.error || null, retry: () => setAttempt(value => value + 1) };
}
