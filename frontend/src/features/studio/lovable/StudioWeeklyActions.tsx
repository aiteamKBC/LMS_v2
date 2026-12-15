import { GuidanceScreenRegistration } from '../ai/GuidanceProvider';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CalendarDays, Upload } from 'lucide-react';
import { useStudioCoaching } from '../coaching/context';
import { studioHomeHref } from '../learning/model';

const action = 'inline-flex items-center justify-center gap-2 rounded-full border border-primary/30 bg-transparent px-3 py-2 text-xs font-semibold text-primary transition hover:bg-sage focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-50';

export function StudioWeeklyActions() {
  const coaching = useStudioCoaching();
  const [requested, setRequested] = useState(false);
  const [message, setMessage] = useState('');

  useEffect(() => {
    if (!requested || coaching?.loading) return;
    setRequested(false);
    if (!coaching || coaching.errors.length) {
      setMessage('Meeting information is unavailable.');
      return;
    }
    const meeting = coaching.current.mcr;
    if (!meeting) {
      setMessage('No assigned meeting in your current programme schedule.');
      return;
    }
    coaching.open(meeting.key, Boolean(meeting.bookingAction));
  }, [requested, coaching]);

  if (coaching?.preview) return null;
  return <>
    <GuidanceScreenRegistration workflow="assignment" page="Week Overview" step="Open Monthly Submission" priority={-20} state="available" next="monthly-submission"
      actions={[{ target: 'monthly-submission', label: 'Monthly Submission', instruction: 'Select Monthly Submission to open your current-month assignment brief.' }]} />
    <GuidanceScreenRegistration workflow="book-mcm" page="Week Overview" step="Open assigned coaching meeting" priority={-20} state={requested ? 'loading' : message ? 'blocked' : 'available'} next="book-mcm"
      errors={message ? ['Meeting information is unavailable. Use the message or calendar retry on the page.'] : []}
      actions={[{ target: 'book-mcm', label: 'Book MCM', instruction: 'Select Book MCM to load your assigned meeting. This does not confirm a booking.', enabled: !requested }]} />
    <div className="flex flex-wrap items-start gap-2">
      <Link data-studio-guide="monthly-submission" to={`${studioHomeHref()}/assignments`} className={action}><Upload size={14} aria-hidden="true" />Monthly Submission</Link>
      <button data-studio-guide="book-mcm" type="button" className={action} disabled={requested} aria-busy={requested || undefined} onClick={() => {
        setMessage('');
        coaching?.requestLoad();
        setRequested(true);
      }}><CalendarDays size={14} aria-hidden="true" />{requested ? 'Opening MCM…' : 'Book MCM'}</button>
    </div>
    {message && <p role="status" className="mt-3 text-sm text-muted-foreground">{message}{!!coaching?.errors.length && <> <Link className="underline" to={`${studioHomeHref()}/calendar`}>Open calendar to retry</Link></>}</p>}
  </>;
}
