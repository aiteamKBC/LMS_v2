import type { ReviewSummaryAddendum } from '@/api/reviewInstances';
import { formatSystemTimestamp } from '@/lib/format';

export function ProgressReviewSummaryAddendum({ addendum }: { addendum?: ReviewSummaryAddendum | null }) {
  if (!addendum) return null;
  return <section aria-label="Approved Meeting Summary addition" className="space-y-2 rounded-xl border border-primary-100 bg-primary-50 p-4 text-sm text-primary-900">
    <h4 className="font-bold">Meeting Summary addition</h4>
    <p className="text-xs text-foreground-600">Approved by {addendum.savedBy} on {formatSystemTimestamp(addendum.savedAt, { dateStyle: 'medium', timeStyle: 'short' })}</p>
    <p className="whitespace-pre-wrap break-words">{addendum.text}</p>
  </section>;
}
