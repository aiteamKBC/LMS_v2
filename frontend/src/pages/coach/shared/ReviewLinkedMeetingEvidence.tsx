import { lazy, Suspense, useEffect, useState } from 'react';
import { coachFetch } from '@/lib/coachFetch';

const SessionDetails = lazy(() => import('@/pages/coaching-recordings/SessionDetails'));

type ReviewIdentity = { reviewKey: string; instanceId?: never } | { instanceId: string; reviewKey?: never };
type MeetingDetails = { eventKey: string; reference?: string; startsAt: string };
type ReviewMeetings = { link: MeetingDetails | null; booking?: MeetingDetails };
const meetingDate = new Intl.DateTimeFormat('en-GB', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'Europe/London',
});

export function ReviewLinkedMeetingEvidence({ reviewKey, instanceId }: ReviewIdentity) {
  const [meetings, setMeetings] = useState<ReviewMeetings>();
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams(reviewKey ? { reviewKey } : { instanceId: instanceId ?? '' });
    async function load() {
      setError(false);
      try {
        const response = await coachFetch(`/coach_api/coach/review-meeting-evidence?${query}`, {
          signal: controller.signal, cache: 'no-store',
        });
        if (!response.ok) throw new Error('The linked meeting could not be loaded.');
        const data: ReviewMeetings = await response.json();
        if (!controller.signal.aborted) setMeetings(data);
      } catch {
        if (!controller.signal.aborted) setError(true);
      }
    }
    void load();
    return () => controller.abort();
  }, [reviewKey, instanceId, retry]);

  if (error) return <p role="alert" className="text-sm text-foreground-600">
    Linked Teams evidence could not be loaded.{' '}
    <button type="button" className="font-semibold text-primary-700 underline" onClick={() => setRetry(value => value + 1)}>Retry</button>
  </p>;
  if (!meetings?.link && !meetings?.booking) return null;

  return <>
    {meetings.link && <ReviewMeetingDetails key={meetings.link.eventKey} meeting={meetings.link} title="Attached Teams evidence" />}
    {meetings.booking && <ReviewMeetingDetails key={meetings.booking.eventKey} meeting={meetings.booking} title="Booked Teams meeting" />}
  </>;
}

function ReviewMeetingDetails({ meeting, title }: { meeting: MeetingDetails; title: string }) {
  const [open, setOpen] = useState(false);
  return <details className="rounded-xl border border-primary-100 bg-white p-4"
    onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer text-sm font-semibold text-primary-800">
      {title} <span className="font-normal text-foreground-600">· {meetingDate.format(new Date(meeting.startsAt))} UK time</span>
    </summary>
    {open && <div className="mt-4">
      <Suspense fallback={<p role="status" className="text-sm">Loading Teams evidence…</p>}>
        <SessionDetails eventKey={meeting.eventKey} reference={meeting.reference}
          category="OTHER" timeZone="Europe/London" checkTranscriptOnOpen={!meeting.reference} />
      </Suspense>
    </div>}
  </details>;
}
