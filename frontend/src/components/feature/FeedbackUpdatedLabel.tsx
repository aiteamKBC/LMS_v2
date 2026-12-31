import { formatSystemTimestamp } from '@/lib/format';

/** Tells the learner this wording replaced feedback they may already have read. */
export function FeedbackUpdatedLabel({ at }: { at?: string | null }) {
  if (!at || !Number.isFinite(Date.parse(at))) return null;
  return <p className="my-2 w-fit rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1 text-xs font-semibold text-amber-900">
    Feedback updated · <time dateTime={at}>{formatSystemTimestamp(at, { dateStyle: 'medium', timeStyle: 'short' })} (UK time)</time>
  </p>;
}
