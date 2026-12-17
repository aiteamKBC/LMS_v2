import type { ReactNode } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';
import { type ReviewBookingFamily } from './nextReviewBooking';

export function NextReviewBookingLink({ family, onBook, busy = false, disabled = false, feedback, booked = false }: {
  family: ReviewBookingFamily;
  onBook: () => void;
  busy?: boolean;
  disabled?: boolean;
  feedback?: ReactNode;
  booked?: boolean;
}) {
  const name = family === 'mcm' ? 'Monthly Coaching Meeting' : 'Progress Review';
  const cardTone = booked ? 'border-background-200 bg-background-50 text-foreground-800'
    : 'border-amber-200 bg-amber-50 text-amber-900';
  const actionTone = booked ? 'border-background-300 text-foreground-900 hover:bg-background-100'
    : 'border-transparent bg-primary-700 text-white hover:bg-primary-800';
  return <div className={`mt-3 rounded-xl border p-3 text-sm ${cardTone}`}>
    <div className={booked ? 'flex flex-wrap items-center justify-between gap-3' : 'space-y-2'}>
      {booked ? <p className="flex min-w-0 items-center gap-2 font-semibold">
        <AppIcon name="ri-checkbox-circle-line" size={18} className="shrink-0 text-emerald-700 dark:text-emerald-400" />
        <span>The next {name} is already booked.</span>
      </p> : <p>The next {name} has not been confirmed as booked.</p>}
      <button type="button" onClick={onBook} disabled={busy || disabled}
        className={`inline-flex min-h-10 max-w-full items-center justify-center rounded-lg border px-4 py-2 font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-700 disabled:opacity-60 ${actionTone}`}>
        {busy ? 'Finding next meeting...' : `${booked ? 'Reschedule' : 'Book'} next ${name}`}
      </button>
    </div>
    {typeof feedback === 'string' && feedback ? <p role="status" className="mt-2 font-semibold">{feedback}</p> : feedback}
  </div>;
}
