import { useEffect, useState } from 'react';
import { fetchLearnerDetail, type LearnerKind } from '@/api/learnerDetail';
import { fetchExtraActivities, type ExtraActivity } from '@/api/extraActivities';
import { monthlyActivities, type MonthlyActivity } from '@/pages/learner/video-watch/monthlyActivities';

export interface MonthlyActivityData {
  /** The full-month reflection table, exactly as the learner's step 5 builds it. */
  table: MonthlyActivity[];
  /** This month's extra activities, listed above the table on the learner page. */
  extras: ExtraActivity[];
  /** Table rows plus extra activities: what the AI draft is given for step 5. */
  forDraft: MonthlyActivity[];
  loading: boolean;
  error: string;
}

const EMPTY: MonthlyActivityData = { table: [], extras: [], forDraft: [], loading: false, error: '' };


/**
 * The learner's completed activities for the report month, from the same
 * learner detail and extra-activity reads the learner's own step 5 uses.
 */
export function useMonthlyActivities(kind: LearnerKind | undefined, learnerId: string | undefined, month: string | undefined): MonthlyActivityData {
  const [state, setState] = useState<MonthlyActivityData>(EMPTY);
  useEffect(() => {
    if (!kind || !learnerId || !month) { setState(EMPTY); return; }
    let active = true;
    const controller = new AbortController();
    setState({ ...EMPTY, loading: true });
    Promise.all([
      fetchLearnerDetail(kind, learnerId, { revalidate: true }),
      fetchExtraActivities(kind, learnerId, month, controller.signal),
    ]).then(([detail, extras]) => {
      if (!active) return;
      const monthExtras = extras.filter(activity => activity.month === month && activity.status !== 'draft');
      setState({
        table: monthlyActivities(detail, month),
        extras: monthExtras,
        forDraft: monthlyActivities(detail, month, monthExtras),
        loading: false,
        error: '',
      });
    }).catch(() => {
      if (active) setState({ ...EMPTY, error: 'The learner\'s activities for this month could not be loaded. Reload to try again.' });
    });
    return () => { active = false; controller.abort(); };
  }, [kind, learnerId, month]);
  return state;
}
