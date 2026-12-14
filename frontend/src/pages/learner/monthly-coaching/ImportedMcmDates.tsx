import type { LearnerCalendarEvent } from '@/api/learnerCalendar';

function dateLabel(value?: string | null): string {
  if (!value) return 'Not recorded';
  const date = new Date(`${value}T12:00:00Z`);
  if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== value) return 'Not recorded';
  return new Intl.DateTimeFormat('en-GB', {
    day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC',
  }).format(date);
}

export default function ImportedMcmDates({ session }: { session: LearnerCalendarEvent }) {
  const review = session.importedReview;
  if (!review) return null;
  const status = review.status.trim().toLowerCase().replace(/[ _]+/g, '-');
  const scheduledInAptem = ['scheduled', 'in-progress'].includes(status);
  return <section className="grid gap-3 sm:grid-cols-2" aria-label="Aptem MCM dates">
    <div className="rounded-xl border border-background-200 bg-white p-3.5">
      <p className="text-xs text-foreground-500">Original target date</p>
      <p className="mt-1 text-sm font-bold text-foreground-800">{dateLabel(review.targetDate)}</p>
    </div>
    {scheduledInAptem && <div className="rounded-xl border border-background-200 bg-white p-3.5">
      <p className="text-xs text-foreground-500">Scheduled in Aptem</p>
      <p className="mt-1 text-sm font-bold text-foreground-800">{review.aptemDateVerified ? dateLabel(review.plannedDate) : 'Date not verified'}</p>
      {review.aptemDateVerified && review.plannedDate && review.plannedTime && <p className="mt-1 text-xs text-foreground-500">{review.plannedTime} · Europe/London</p>}
    </div>}
  </section>;
}
