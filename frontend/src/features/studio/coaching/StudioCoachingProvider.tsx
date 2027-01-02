import { useScreenGuidance } from '../ai/guidance';
import { GuidanceScreenRegistration } from '../ai/GuidanceProvider';
import { lazy, Suspense, useCallback, useEffect, useState, type ReactNode } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { fetchLearnerCalendarEvents, type LearnerCalendarResponse } from '@/api/learnerCalendar';
import { fetchLearnerReviewSessions } from '@/api/reviewSessions';
import type { LearnerKind } from '@/api/learnerDetail';
import type { AttendanceLecture } from '@/api/attendanceLectures';
import { CalendarEventDialog } from '@/components/feature/CalendarEventDialog';
import { meetingBookingWarning } from '@/pages/learner/reviews/meetingBooking';
import { useLectureClock } from '@/pages/learner/attendance/liveLecture';
import { useStudioIdentity, type StudioLearnerIdentity } from '../learning/useStudioLearning';
import { StudioCoachingContext } from './context';
import { combineMeetingSources, studioMeetings } from './model';
import { StudioMeetingAction, StudioMeetingInformation } from './StudioCoachingSection';
import tokens from '../shared/studioTokens.module.css';

const MeetingBookingDialog = lazy(() => import('@/pages/learner/reviews/MeetingBookingDialog'));
const noSnapshot = (): LearnerCalendarResponse | undefined => undefined;
const noLectures: AttendanceLecture[] = [];
function verified(data: LearnerCalendarResponse, kind: LearnerKind, id: string) {
  if (data.learner?.kind !== kind || String(data.learner.id) !== id || !Array.isArray(data.events)) throw new Error('Could not verify meeting ownership.');
  return data;
}
const readCalendar = async (kind: LearnerKind, id: string, _signal?: AbortSignal, fresh = false) => verified(await fetchLearnerCalendarEvents(kind, id, { revalidate: fresh }), kind, id);
const readReviews = async (kind: LearnerKind, id: string) => verified(await fetchLearnerReviewSessions(kind, id, true), kind, id);

export function StudioCoachingProvider({ children }: { children: ReactNode }) {
  const identity = useStudioIdentity();
  const { auth } = useAuth();
  if (!identity || !auth.account) return <>{children}</>;
  return <AccountCoaching key={`${auth.account.id}:${identity.kind}:${identity.id}`} identity={identity} preview={auth.account.role !== 'learner'}>{children}</AccountCoaching>;
}

function AccountCoaching({ identity, preview, children }: { identity: StudioLearnerIdentity; preview: boolean; children: ReactNode }) {
  const { pathname } = useLocation();
  const basePath = preview ? `/studio/${identity.kind}/${identity.id}` : '/studio';
  const [requested, setRequested] = useState(false);
  const requestLoad = useCallback(() => setRequested(true), []);
  const relativePath = pathname.slice(basePath.length).replace(/\/$/, '');
  const isHome = ['', '/my-learning'].includes(relativePath) || /^\/week\/[^/]+\/[^/]+(?:\/|$)/.test(relativePath);
  const isAssignment = /^\/assignments(?:\/|$)/.test(relativePath);
  const active = requested || (!isHome && !isAssignment);
  // Once a Studio page needs these shared sources, keep their subscriptions
  // alive until the account/learner changes or the shell is left.
  useEffect(() => { if (active) requestLoad(); }, [active, requestLoad]);
  const calendar = useLiveLearnerRead(identity.kind, identity.id, true, readCalendar, noSnapshot, active, 'calendar');
  const reviews = useLiveLearnerRead(identity.kind, identity.id, true, readReviews, noSnapshot, active, 'calendar');
  const combined = combineMeetingSources(calendar.error ? null : calendar.data, reviews.error ? null : reviews.data);
  const now = useLectureClock(noLectures);
  const meetings = studioMeetings(combined, now);
  const [selection, setSelection] = useState<{ key: string; booking: boolean } | null>(null);
  useEffect(() => setSelection(null), [pathname]);
  const [notice, setNotice] = useState('');
  const guidance = useScreenGuidance();
  const [guidanceResult, setGuidanceResult] = useState<{ review: boolean; warning: boolean } | null>(null);
  const selected = meetings.all.find(item => item.key === selection?.key);
  const errors = [calendar.error && 'Coaching meetings could not be loaded.', reviews.error && 'Progress Reviews could not be loaded.'].filter(message => Boolean(message));
  const refresh = () => { calendar.refresh(); reviews.refresh(); };
  const open = (key: string, booking = false) => {
    requestLoad();
    const meeting = meetings.all.find(item => item.key === key);
    if (!meeting || (booking && (preview || (!meeting.bookingAction && !meeting.canReschedule)))) return;
    setNotice(''); setGuidanceResult(null);
    setSelection({ key, booking });
  };
  return <StudioCoachingContext.Provider value={{ ...meetings, calendar: combined, loading: !active || calendar.loading || reviews.loading, errors, preview, basePath, requestLoad, refresh, open }}>
    {children}
    {guidanceResult && guidance.context?.workflow === (guidanceResult.review ? 'progress-reviews' : 'book-mcm') && <GuidanceScreenRegistration workflow={guidanceResult.review ? 'progress-reviews' : 'book-mcm'} page="Coaching & Reviews" step={guidanceResult.warning ? 'Booking saved with a warning' : 'Booking updated'} priority={5}
      state={guidanceResult.warning ? 'blocked' : 'complete'} errors={guidanceResult.warning ? ['Read the booking warning on the page. A local save does not confirm calendar synchronization.'] : []} actions={[]} />}
    {notice && <div role="status" className={`${tokens.theme} fixed bottom-5 right-5 z-50 max-w-sm rounded-2xl border border-[var(--studio-border-strong)] bg-[var(--studio-surface)] p-4 text-sm text-[var(--studio-text)] shadow-lg`}>{notice}<button type="button" className="ml-3 underline" onClick={() => setNotice('')}>Dismiss</button></div>}
    {selected && selection?.booking && !preview && <Suspense fallback={<CalendarEventDialog title="Loading booking" onClose={() => setSelection(null)}><p role="status">Opening your booking form…</p></CalendarEventDialog>}>
      <MeetingBookingDialog session={selected.session} title={selected.session.title} learner={identity} rules={combined?.bookingCalendar ?? null}
        coachName={combined?.currentCoach?.name || selected.session.coachName} calendarHref={`${basePath}/calendar?connect=calendar`}
        onClose={() => setSelection(null)} onBooked={response => {
          // The confirmed mutation already invalidates these calendar reads.
          setSelection(null);
          setNotice(response.warning || 'Your booking has been updated.');
          setGuidanceResult({ review: selected.session.source !== 'mcr', warning: !!response.warning });
        }} />
    </Suspense>}
    {selected && !selection?.booking && <CalendarEventDialog title={selected.session.title} onClose={() => setSelection(null)}
      badges={<span>{selected.statusLabel}</span>} actions={<StudioMeetingAction meeting={selected} details />}>
      <StudioMeetingInformation meeting={selected} />
      {meetingBookingWarning(selected.session) && <p role="status" className="mt-3 text-sm">{meetingBookingWarning(selected.session)}</p>}
      <Link className="mt-5 inline-block text-sm underline" onClick={() => setSelection(null)} to={`${basePath}/calendar?event=${encodeURIComponent(selected.session.eventKey)}${selected.date ? `&date=${selected.date}` : ''}`}>View calendar and meeting record</Link>
    </CalendarEventDialog>}
  </StudioCoachingContext.Provider>;
}
