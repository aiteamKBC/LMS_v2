// ============================================================================
// Reported messages — for the staff named as reviewers. The API refuses
// everybody else, administrators included, and this page then shows its reason.
// ============================================================================
import { useEffect, useRef, useState } from 'react';
import { closeMessageReport, fetchMessageReports, reportFileUrl, reportImageUrl, reportVoiceUrl, type MessageReport, type ReportStatus } from '@/api/messageReports';
import { FileCard } from '@/components/messaging/FileCard';
import { Pictures } from '@/components/messaging/Pictures';
import { VoiceMessage } from '@/components/messaging/VoiceMessage';
import { useToast } from '@/hooks/useToast';
import { formatSystemTimestamp } from '@/lib/format';
import { AdminPage, DataPanel, StatusBadge } from '@/pages/admin/_shared/AdminPage';

const REASONS: Record<MessageReport['reason'], string> = {
  bullying: 'Bullying', inappropriate: 'Inappropriate', spam: 'Spam', safety: 'Safety concern', other: 'Other',
};
const button = 'min-h-9 rounded-full border border-primary-300 px-4 text-xs font-semibold text-primary-700 hover:bg-primary-50 disabled:cursor-not-allowed disabled:opacity-60';

const time = (value: string) =>
  formatSystemTimestamp(value, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });

function place({ kind, group }: MessageReport['conversation']) {
  if (kind === 'group') return `Group chat: ${group}`;
  return kind === 'coach' ? 'Learner and coach chat' : `Private chat in ${group}`;
}

export default function MessageReportsPage() {
  const toast = useToast();
  const [status, setStatus] = useState<ReportStatus>('open');
  const [reports, setReports] = useState<MessageReport[]>([]);
  const [before, setBefore] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const shown = useRef(status);
  shown.current = status;

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    fetchMessageReports(status, null, controller.signal)
      .then(data => { setReports(data.reports); setBefore(data.before); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load reports.'); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [status, version]);

  /** One action at a time; its result is dropped if the list has since been switched. */
  const act = async (action: () => Promise<() => void>) => {
    setBusy(true);
    try {
      const apply = await action();
      if (shown.current === status) apply();
    } catch (reason) {
      toast.error('Something went wrong', reason instanceof Error ? reason.message : 'Please try again.');
    } finally {
      setBusy(false);
    }
  };

  const close = (id: number) => act(async () => {
    await closeMessageReport(id);
    toast.success('Report closed');
    return () => setReports(current => current.filter(item => item.id !== id));
  });

  const older = () => act(async () => {
    const data = await fetchMessageReports(status, before);
    return () => { setReports(current => [...current, ...data.reports]); setBefore(data.before); };
  });

  return (
    <AdminPage
      title="Reported messages"
      subtitle="Chat messages reported by learners and coaches"
      icon="ri-flag-line"
      heroTitle="Reported messages"
      heroBlurb="Chat messages that learners and coaches have reported. Closing a report records who closed it; it does not change the message."
    >
      <div role="group" aria-label="Report status" className="flex gap-2">
        {(['open', 'closed'] as const).map(value => (
          <button key={value} type="button" aria-pressed={status === value} onClick={() => setStatus(value)}
            className={`${button} ${status === value ? 'bg-primary-100' : ''}`}>
            {value === 'open' ? 'Open' : 'Closed'}
          </button>
        ))}
      </div>
      <DataPanel
        loading={loading}
        error={error}
        empty={reports.length === 0 && !before}
        emptyMessage={status === 'open' ? 'No open reports.' : 'No closed reports.'}
        emptyIcon="ri-flag-line"
        onRetry={() => setVersion(value => value + 1)}
      >
        <ul aria-label="Reports" className="space-y-3">
          {reports.map(report => (
            <li key={report.id} className="rounded-2xl border border-[var(--kbc-border)] bg-[var(--kbc-surface)] p-4 text-sm text-foreground-700">
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge status={REASONS[report.reason]} tone={report.reason === 'safety' ? 'bad' : 'warn'} />
                <span className="text-xs text-foreground-500">{place(report.conversation)}</span>
              </div>
              <p className="mt-2 text-xs text-foreground-500">
                {report.message.sender} ({report.message.senderRole}) wrote on {time(report.message.createdAt)}:
              </p>
              {report.message.body && <blockquote dir="auto" className="mt-1 whitespace-pre-wrap break-words border-l-2 border-primary-300 pl-3 text-foreground-900">{report.message.body}</blockquote>}
              {report.message.images.length > 0 && <div className="mt-2"><Pictures images={report.message.images} sender={report.message.sender} urlOf={(id, small) => reportImageUrl(report.id, id, small)} /></div>}
              {report.message.voice && <div className="mt-2"><VoiceMessage url={reportVoiceUrl(report.id)} seconds={report.message.voice.seconds} sender={report.message.sender} /></div>}
              {report.message.file && <div className="mt-2 max-w-sm"><FileCard file={report.message.file} url={reportFileUrl(report.id)} /></div>}
              <p className="mt-2 text-xs text-foreground-500">Reported by {report.reportedBy} on {time(report.createdAt)}</p>
              {report.note && <p dir="auto" className="mt-1 whitespace-pre-wrap break-words">{report.note}</p>}
              {report.closedAt
                ? <p className="mt-2 text-xs font-medium">Closed by {report.closedBy} on {time(report.closedAt)}</p>
                : <button type="button" disabled={busy} onClick={() => void close(report.id)} className={`${button} mt-3`}
                  aria-label={`Close the report about ${report.message.sender}`}>Close report</button>}
            </li>
          ))}
        </ul>
        {before && <button type="button" disabled={busy} onClick={() => void older()} className={`${button} mt-3`}>Load older reports</button>}
      </DataPanel>
    </AdminPage>
  );
}
