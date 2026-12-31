import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { useLearnerMetrics } from '@/hooks/useLearnerMetrics';
import { fetchLearnerCalendarEvents, type LearnerCalendarResponse } from '@/api/learnerCalendar';
import { fetchAttendanceWorkspace, peekAttendanceWorkspace, type AttendanceLecture } from '@/api/attendanceLectures';
import { fetchDashboardMonthly, peekDashboardMonthly, invalidateDashboardMonthly } from '@/api/dashboardMonthly';
import { overviewWeek } from '@/api/learnerOverview';
import { feedbackUpdates } from '@/api/feedbackUpdates';
import type { LearnerKind } from '@/api/learnerDetail';
import { useLectureClock } from '@/pages/learner/attendance/liveLecture';
import { useStudioIdentity, type StudioLearnerIdentity } from '../learning/useStudioLearning';
import { studioReminders, reminderVersion } from './model';
import { StudioReminderContext } from './context';
import { useStudioCoaching } from '../coaching/context';

const readCalendar = async (kind: LearnerKind, id: string, _signal?: AbortSignal, fresh = false) => {
  const data = await fetchLearnerCalendarEvents(kind, id, { revalidate: fresh });
  if (String(data.learner?.id) !== id || data.learner.kind !== kind || !Array.isArray(data.events)) throw new Error('Could not verify the learner calendar.');
  return data;
};
const noCalendarSnapshot = (): LearnerCalendarResponse | undefined => undefined;
const readMonth = (kind: LearnerKind, id: string, signal?: AbortSignal, fresh = false) => {
  if (fresh) invalidateDashboardMonthly(kind, id);
  return fetchDashboardMonthly(kind, id, '', signal);
};
const peekMonth = (kind: LearnerKind, id: string) => peekDashboardMonthly(kind, id, '');
const noLectures: AttendanceLecture[] = [];

function useReminderData(identity: StudioLearnerIdentity, enabled: boolean) {
  const { kind, id } = identity;
  const coaching = useStudioCoaching();
  // Retain cached data while deferring initial network reads on Home.
  const calendar = useLiveLearnerRead(kind, id, !coaching, readCalendar, noCalendarSnapshot, enabled);
  const lectures = useLiveLearnerRead(kind, id, true, fetchAttendanceWorkspace, peekAttendanceWorkspace, enabled);
  const monthly = useLiveLearnerRead(kind, id, true, readMonth, peekMonth, enabled);
  const week = useLiveLearnerRead(kind, id, true, overviewWeek.read, overviewWeek.peek, enabled);
  const feedback = useLiveLearnerRead(kind, id, true, feedbackUpdates.read, feedbackUpdates.peek, enabled);
  const metrics = useLearnerMetrics(kind, id, enabled);
  const now = useLectureClock(lectures.error ? noLectures : lectures.data?.lectures ?? noLectures);
  const sources = [lectures, monthly, week, metrics, feedback];
  const names = ['Learning sessions', 'Monthly OTJH', 'Learning deadlines', 'Programme OTJH', 'Coach feedback updates'];
  return {
    items: studioReminders({ identity, now, calendar: coaching ? coaching.calendar : calendar.error ? null : calendar.data, lectures: lectures.error ? null : lectures.data, monthly: monthly.error ? null : monthly.data, week: week.error ? null : week.data, feedback: feedback.error ? null : feedback.data }),
    metrics: metrics.error ? null : metrics.data,
    loading: !enabled || (coaching?.loading ?? calendar.loading) || sources.some(source => source.loading),
    errors: [...(coaching?.errors ?? (calendar.error ? ['Coaching meetings could not be loaded.'] : [])), ...sources.flatMap((source, index) => source.error ? [`${names[index]} could not be loaded.`] : [])],
    refresh: () => { (coaching?.refresh ?? calendar.refresh)(); sources.forEach(source => source.refresh()); },
  };
}

export function StudioRemindersProvider({ children }: { children: ReactNode }) {
  const identity = useStudioIdentity();
  const { auth } = useAuth();
  if (!identity || !auth.account) return <>{children}</>;
  return <AccountReminders key={`${auth.account.id}:${identity.kind}:${identity.id}`} identity={identity} accountId={auth.account.id} preview={auth.account.role !== 'learner'}>{children}</AccountReminders>;
}

function AccountReminders({ identity, accountId, preview, children }: { identity: StudioLearnerIdentity; accountId: number; preview: boolean; children: ReactNode }) {
  const basePath = preview ? `/studio/${identity.kind}/${identity.id}` : '/studio';
  const { pathname } = useLocation();
  const [requested, setRequested] = useState(false);
  const requestLoad = useCallback(() => setRequested(true), []);
  const normalizedPath = pathname.replace(/\/$/, '');
  // The retired page redirects to Home; do not start sources before that redirect.
  const isHome = normalizedPath === basePath || normalizedPath === `${basePath}/my-learning` || /^\/week\/[^/]+\/[^/]+(?:\/|$)/.test(normalizedPath.slice(basePath.length));
  // Assignment content has no dependency on dashboard reminders. Load them
  // when requested, without competing with the assignment's own reads.
  const isAssignment = /^\/assignments(?:\/|$)/.test(normalizedPath.slice(basePath.length));
  const sourcesActive = (!isHome && !isAssignment) || requested;
  // Returning to a deferred page must not tear down and restart shared reads.
  useEffect(() => { if (sourcesActive) requestLoad(); }, [sourcesActive, requestLoad]);
  const data = useReminderData(identity, sourcesActive);
  const key = `student-home-notifications:${accountId}:${identity.kind}:${identity.id}`;
  const [seen, setSeen] = useState<string[]>(() => {
    try { const value: unknown = JSON.parse(localStorage.getItem(key) || '[]'); return Array.isArray(value) ? value.filter((entry): entry is string => typeof entry === 'string') : []; }
    catch { return []; }
  });
  const active = data.items.filter(item => item.status !== 'completed');
  const unread = active.filter(item => !seen.includes(reminderVersion(item))).length;
  const markRead = () => {
    if (preview) return;
    const next = [...new Set([...seen, ...active.map(reminderVersion)])].slice(-100);
    setSeen(next);
    try { localStorage.setItem(key, JSON.stringify(next)); } catch { /* Read state remains usable in memory, like Student Home. */ }
  };
  return <StudioReminderContext.Provider value={{ ...data, requestLoad, preview, basePath, unread, markRead }}>{children}</StudioReminderContext.Provider>;
}
