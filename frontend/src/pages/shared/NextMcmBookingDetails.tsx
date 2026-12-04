import { formatDateLabel } from '@/pages/coach/shared/calendarEvents';
import { confirmedNextMcmBooking, type NextBookingEvent, type NextBookingResult, type ReviewBookingFamily } from './nextReviewBooking';

export function NextMcmBookingDetails({ result, loading, error, onRetry, family = 'mcm' }: {
  result: NextBookingResult<NextBookingEvent> | null;
  loading: boolean;
  error?: string;
  onRetry?: () => void;
  family?: ReviewBookingFamily;
}) {
  const name = family === 'mcm' ? 'MCM' : 'Progress Review';
  if (loading) return <p role="status" className="text-sm text-foreground-600">Checking the next {name} booking...</p>;
  if (error) return <p role="alert" className="text-sm text-red-700">Could not verify the next {name} booking: {error} {onRetry && <button type="button" onClick={onRetry} className="font-semibold underline">Retry</button>}</p>;

  const booked = confirmedNextMcmBooking(result);
  if (booked) return <p role="status" className="text-sm font-semibold text-emerald-800">
    Next {name} booked for <time dateTime={`${booked.scheduledDate}T${booked.scheduledTime}`}>{formatDateLabel(booked.scheduledDate)} at {booked.scheduledTime!.slice(0, 5)}</time> (UK time).
  </p>;

  return <p role="alert" className="text-sm text-amber-800">
    {result?.kind === 'booked' ? 'The booking has no confirmed date and time yet.' : `No booking for the next ${name} has been confirmed.`}
  </p>;
}
