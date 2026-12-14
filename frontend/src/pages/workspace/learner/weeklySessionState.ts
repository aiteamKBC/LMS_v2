import type { CurriculumRow } from '@/pages/learner/training-plan-timeline/model';

type SessionRow = Extract<CurriculumRow, { kind: 'session' }>;
export type SessionState = 'attended' | 'missed' | 'upcoming' | 'live' | 'unscheduled' | 'unmarked' | 'cancelled';

/** Existing weekly Tab View state calculation, shared without changing its rules. */
export function sessionState(week: SessionRow, now: number): SessionState {
  if (!week.start) return 'unscheduled';
  const start = Date.parse(week.start);
  if (!Number.isFinite(start)) return 'unscheduled';
  if (now < start) return 'upcoming';
  const end = week.minutes != null && week.minutes > 0 ? start + week.minutes * 60_000 : null;
  if (week.attended === true) return 'attended';
  if (week.attended === false && end != null && now >= end) return 'missed';
  return end != null && now >= end ? 'unmarked' : 'live';
}

/** Preserve the weekly Tab View one-hour joining window in both views. */
export function weeklySessionJoinState(week: SessionRow, now: number, derivedState?: SessionState) {
  const state = derivedState ?? sessionState(week, now);
  const canJoin = state === 'live' || (state === 'upcoming' && now >= Date.parse(week.start as string) - 60 * 60_000);
  return { state, canJoin };
}
