import type { FeedbackRecipient } from '@/api/feedback';
import { formatSystemTimestamp } from '@/lib/format';

const labels = {
  not_sent: 'Not sent', pending: 'Pending', retry: 'Retry pending',
  sending: 'Sending', sent: 'Sent', skipped: 'Skipped', failed: 'Failed',
  uncertain: 'Send status unknown', unavailable: 'Status unavailable',
};

export function AssignmentEmailStatus({ email }: { email: FeedbackRecipient['assignmentEmail'] }) {
  const status = email?.status ?? 'unavailable';
  const sentAt = status === 'sent' ? email?.sentAt : null;
  const tone = status === 'sent' ? 'bg-emerald-100 text-emerald-700'
    : status === 'failed' ? 'bg-red-100 text-red-700'
    : status === 'uncertain' ? 'bg-amber-100 text-amber-800' : 'bg-background-200 text-foreground-600';
  return <>
    <span className={`inline-block rounded-full px-2 py-1 text-[10px] font-semibold ${tone}`}>
      {labels[status]}
    </span>
    {sentAt && <time dateTime={sentAt} className="mt-1 block whitespace-nowrap text-[10px] text-foreground-500">
      {formatSystemTimestamp(sentAt, { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZoneName: 'short' })}
    </time>}
  </>;
}
