import { withCoachViewAs } from '@/lib/coachViewAs';
import type { Learner } from '@/pages/coach/caseload/types';

export type PlanUpdate = Pick<Learner, 'activityPlan' | 'activityPlanState' | 'activityPlanCalculatedAt' | 'completedRecords'>
  & { learnerId: string; removed?: boolean };

export function subscribeActivityPlans(ids: string[], onPlans: (rows: PlanUpdate[]) => void, onDisconnect: () => void) {
  const selected = new Set(ids);
  let active = true;
  const url = withCoachViewAs(`/coach_api/coach/dashboard/activity-plan-events?learnerIds=${ids.join(',')}`);
  const events = new EventSource(url, { withCredentials: true });
  const stop = () => { active = false; events.close(); };
  const disconnected = () => {
    if (!active) return;
    stop(); // Disable EventSource's implicit timer/reconnect/read loop.
    onDisconnect();
  };
  events.addEventListener('plans', event => {
    if (!active) return;
    try {
      const rows: PlanUpdate[] = JSON.parse((event as MessageEvent).data);
      if (!Array.isArray(rows) || rows.length > 25) throw new Error('Invalid activity event');
      for (const row of rows) {
        if (!row || !selected.has(row.learnerId)) throw new Error('Unexpected learner');
        if (row.removed === true) continue;
        if (!['ready', 'pending', 'updating', 'unavailable'].includes(row.activityPlanState || '')) throw new Error('Invalid state');
        const plan = row.activityPlan;
        if (plan && (!Number.isInteger(plan.completed) || !Number.isInteger(plan.total)
          || plan.completed < 0 || plan.total < plan.completed
          || (plan.total === 0 ? plan.percent !== null : typeof plan.percent !== 'number'
            || !Number.isFinite(plan.percent) || plan.percent < 0 || plan.percent > 100))) throw new Error('Invalid plan');
        if (row.completedRecords !== undefined && (!Number.isInteger(row.completedRecords) || Number(row.completedRecords) < 0)) throw new Error('Invalid record count');
      }
      onPlans(rows);
    } catch { disconnected(); }
  });
  events.addEventListener('unavailable', disconnected);
  events.onerror = disconnected;
  return stop;
}

export function applyPlanUpdates<T extends { id: string }>(rows: T[], updates: PlanUpdate[]): T[] {
  const byId = new Map(updates.map(row => [row.learnerId, row]));
  return rows.flatMap(row => {
    const update = byId.get(row.id);
    if (!update) return [row];
    if (update.removed) return [];
    // Only this projection's fields may change. Hours and attendance are not
    // part of the activity event contract.
    return [{ ...row, activityPlan: update.activityPlan, activityPlanState: update.activityPlanState,
      activityPlanCalculatedAt: update.activityPlanCalculatedAt,
      ...(update.completedRecords === undefined ? {} : { completedRecords: update.completedRecords }) }];
  });
}
