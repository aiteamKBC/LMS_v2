import type { LearnerCalendarResponse } from '@/api/learnerCalendar';
import type { AttendanceWorkspace } from '@/api/attendanceLectures';
import { isMadeUpLecture } from '@/api/attendanceLectures';
import type { DashboardMonthlyPlan } from '@/api/dashboardMonthly';
import type { OverviewWeek } from '@/api/learnerOverview';
import { feedbackUpdateDetail, feedbackUpdateHref, feedbackUpdateTitle, type FeedbackUpdates } from '@/api/feedbackUpdates';
import { meetingBookingWarning } from '@/pages/learner/reviews/meetingBooking';
import { studioMeetings } from '../coaching/model';
import { reviewAttendanceResult } from '@/lib/reviewAttendance';
import { isLectureJoinable, lectureJoinUrl, lectureToday } from '@/pages/learner/attendance/liveLecture';
import { learnerHref } from '@/lib/learnerRoutes';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';

export type ReminderCategory = 'coaching' | 'sessions' | 'otjh' | 'deadlines' | 'feedback';
export type ReminderStatus = 'upcoming' | 'action-required' | 'missed' | 'overdue' | 'completed' | 'information';
export interface StudioReminder {
  id: string;
  category: ReminderCategory;
  status: ReminderStatus;
  title: string;
  detail: string;
  date: string | null;
  time?: string | null;
  statusLabel: string;
  href: string;
  actionLabel: string;
  joinUrl?: string | null;
  meetingKey?: string;
}
export const reminderCategories: Record<ReminderCategory, string> = {
  coaching: 'Coaching meetings', sessions: 'Learning sessions', otjh: 'OTJH', deadlines: 'Learning deadlines', feedback: 'Coach feedback',
};
export const reminderStatuses: Record<ReminderStatus, string> = {
  upcoming: 'Upcoming', 'action-required': 'Action required', missed: 'Missed', overdue: 'Overdue', completed: 'Completed', information: 'Information',
};
export const needsReminderAction = (item: StudioReminder) => ['action-required', 'missed', 'overdue'].includes(item.status);
// Same account/device read-version format as StudentHomeHeader. Changed dates or text become unread again.
export const reminderVersion = (item: StudioReminder) => JSON.stringify([item.id, item.time ? `${item.date}T${item.time}` : item.date, item.title, `${item.status}: ${item.detail}`]);

const ukDate = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/London' });
const ukTime = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

/** Presentation of existing decisions only; never schedules, books or writes notifications. */
export function studioReminders({ identity, calendar, lectures, monthly, week, feedback, now }: {
  identity: StudioLearnerIdentity;
  calendar?: LearnerCalendarResponse | null;
  lectures?: AttendanceWorkspace | null;
  monthly?: DashboardMonthlyPlan | null;
  week?: OverviewWeek | null;
  feedback?: FeedbackUpdates | null;
  now: number;
}): StudioReminder[] {
  const today = lectureToday(now);
  const items: StudioReminder[] = [];
  for (const state of studioMeetings(calendar, now).all) {
    const event = state.session;
    const missed = reviewAttendanceResult(event) === 'missed';
    const completed = state.statusLabel === 'Completed' || state.statusLabel === 'Attended';
    if (state.statusLabel === 'Cancelled') continue;
    const warning = meetingBookingWarning(event);
    items.push({
      id: `coaching:${event.calendarEventKey || event.eventKey || event.id}`,
      category: 'coaching', status: completed ? 'completed' : missed ? 'missed' : state.needsAction ? 'action-required' : state.group === 'upcoming' ? 'upcoming' : 'information',
      title: event.title || 'Monthly Coaching Meeting', statusLabel: state.statusLabel,
      detail: [state.description, warning].filter(Boolean).join(' '), date: state.date,
      time: state.booked ? event.scheduledTime : null,
      href: `/studio/calendar?event=${encodeURIComponent(event.eventKey)}${state.date ? `&date=${state.date}` : ''}`,
      actionLabel: state.primaryLabel,
      meetingKey: state.key,
      joinUrl: state.joinUrl,
    });
  }
  for (const lecture of lectures?.lectures ?? []) {
    if (lecture.status === 'cancelled') continue;
    const recovered = isMadeUpLecture(lecture) || lecture.catchupStatus === 'completed';
    const complete = recovered || ['completed', 'late'].includes(lecture.status);
    const missed = lecture.status === 'absent' && !complete;
    const upcoming = ['upcoming', 'in_progress'].includes(lecture.status);
    items.push({
      id: `session:${lecture.id}`,
      category: 'sessions', status: complete ? 'completed' : missed ? 'missed' : upcoming ? 'upcoming' : 'information',
      title: lecture.title, date: lecture.date || null, time: lecture.startTime,
      statusLabel: recovered ? 'Catch-up completed' : lecture.status.replaceAll('_', ' '),
      detail: [lecture.module, missed ? 'Your attendance record shows this session was missed. Open attendance for the available recovery options.' : recovered ? 'Your recovery is recorded; the original attendance history is preserved.' : 'Assigned learning session.'].filter(Boolean).join(' · '),
      href: learnerHref('attendance', identity.kind, identity.id), actionLabel: missed ? 'View recovery options' : 'View session in Attendance',
      joinUrl: isLectureJoinable(lecture, now) ? lectureJoinUrl(lecture) : null,
    });
  }
  if (monthly && /\d/.test(`${monthly.summary.requiredHours}${monthly.summary.achievedHours}`)) {
    const behind = monthly.summary.differenceDirection === 'down';
    items.push({ id: `otjh:${monthly.month}`, category: 'otjh', status: behind ? 'action-required' : 'information',
      title: behind ? 'Monthly OTJH below target' : 'Monthly OTJH progress',
      statusLabel: behind ? 'Below monthly target' : 'Monthly summary', date: null,
      detail: `${monthly.title} · Expected: ${monthly.summary.requiredHours} · Achieved: ${monthly.summary.achievedHours} · Difference: ${monthly.summary.difference}`,
      href: '/studio/learning-record?view=hours', actionLabel: 'View OTJH progress',
    });
  }
  for (const deadline of week?.deadlines ?? []) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(deadline.date) || !Number.isFinite(Date.parse(deadline.date))) continue;
    // The server supplies outstanding deadlines only, excluding uncertain metadata and completed work.
    const overdue = deadline.date < today;
    items.push({ id: `deadline:${deadline.id}`, category: 'deadlines', status: overdue ? 'overdue' : 'upcoming',
      title: deadline.title, date: deadline.date, statusLabel: overdue ? 'Overdue' : 'Due',
      detail: deadline.type === 'assignment' ? 'Outstanding assignment deadline.' : 'Outstanding checkpoint deadline.',
      href: `${learnerHref('modules', identity.kind, identity.id)}?subject=${encodeURIComponent(deadline.subjectId)}`,
      actionLabel: deadline.type === 'assignment' ? 'Open assignment module' : 'Open activity module',
    });
  }
  for (const update of feedback?.updates ?? []) {
    const at = new Date(update.updatedAt);
    if (!Number.isFinite(at.getTime())) continue;
    // The edit time is part of the identity, so a second edit is unread again.
    items.push({ id: `feedback:${update.id}:${update.updatedAt}`, category: 'feedback', status: 'information',
      title: feedbackUpdateTitle(update), statusLabel: 'Updated', detail: feedbackUpdateDetail(update),
      date: ukDate.format(at), time: ukTime.format(at),
      href: feedbackUpdateHref(update, identity.kind, identity.id), actionLabel: 'View feedback',
    });
  }
  const unique = new Map<string, StudioReminder>();
  for (const item of items) if (!unique.has(item.id)) unique.set(item.id, item);
  return [...unique.values()].sort((a, b) => `${a.date || '9999-12-31'}T${a.time || '23:59'}`.localeCompare(`${b.date || '9999-12-31'}T${b.time || '23:59'}`) || a.id.localeCompare(b.id));
}
