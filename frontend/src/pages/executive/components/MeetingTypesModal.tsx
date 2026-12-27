import { RecordingButton } from '@/components/feature/RecordingControls';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { qualityReviewTickets, qualityTicketBucket, type QualityReviewTicket, type QualityTicketBucket } from '@/api/coachingQualityReviews';
import type { QualityRecord } from "@/types/qms";
import { qualityFormTypeLabel } from '@/pages/curriculum/quality-tickets/formTypes';
import { qualityTicketsFormHref } from '@/pages/curriculum/quality-tickets/links';

interface MeetingTypesModalProps {
  records: QualityRecord[];
  onClose: () => void;
}

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`;

function ticketCountLabel(ids: string[], tickets: Record<string, QualityReviewTicket>) {
  const counts: Record<QualityTicketBucket, number> = { open: 0, closed: 0, pending: 0, unavailable: 0, none: 0 };
  ids.forEach(id => { counts[qualityTicketBucket(tickets[id])] += 1; });
  const linked = ids.length - counts.none;
  return `${counts.open} open · ${counts.closed} closed${counts.pending ? ` · ${counts.pending} syncing` : ''}`
    + `${counts.unavailable ? ` · ${counts.unavailable} unavailable` : ''} Quality ticket${linked === 1 ? '' : 's'}`;
}

export default function MeetingTypesModal({ records, onClose }: MeetingTypesModalProps) {
  const [ticketEpoch, setTicketEpoch] = useState(0);
  // Drafts are included so a completed audit saved back to draft never hides its ticket.
  const audits = records.filter(record => record.category === 'Quality Audit');
  const idsKey = audits.map(record => record.id).sort().join(',');
  const [ticketState, setTicketState] = useState<{ key: string; tickets: Record<string, QualityReviewTicket>; error: string } | null>(null);
  useEffect(() => {
    if (!idsKey) return;
    let active = true;
    void qualityReviewTickets(idsKey.split(',')).then(tickets => {
      if (active) setTicketState({ key: idsKey, tickets, error: '' });
    }).catch(reason => {
      if (active) setTicketState({ key: idsKey, tickets: {}, error: reason instanceof Error ? reason.message : 'Ticket counts could not be loaded.' });
    });
    return () => { active = false; };
  }, [idsKey, ticketEpoch]);
  const tickets = !idsKey ? {} : ticketState?.key === idsKey && !ticketState.error ? ticketState.tickets : null;
  const listed = audits.filter(record => record.reviewStatus === 'completed' || Boolean(tickets?.[record.id]));
  // Grouped by the label staff see, so two forms never show as duplicate rows.
  const types = [...listed
    .reduce((map, record) => {
      const label = qualityFormTypeLabel(record.formName, record.formId);
      const current = map.get(label) ?? { id: label, label, count: 0, ids: [] as string[] };
      if (record.reviewStatus === 'completed') current.count += 1;
      current.ids.push(record.id);
      map.set(label, current);
      return map;
    }, new Map<string, { id: string; label: string; count: number; ids: string[] }>())]
    .map(([, value]) => value)
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
  return (
    <div className="fixed inset-0 z-[90] flex items-center justify-center bg-foreground-950/35 p-2 sm:p-4" role="presentation" onMouseDown={onClose}>
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="meeting-types-title"
        className="flex max-h-[90dvh] w-full max-w-xl flex-col rounded-2xl border border-background-200 bg-background-50 p-5 shadow-xl"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="font-label text-[10.5px] font-semibold uppercase tracking-[0.12em] text-primary-700">Completed audits</p>
            <h2 id="meeting-types-title" className="mt-1 font-heading text-lg font-semibold text-foreground-950">Meeting types</h2>
            <p className="mt-1 text-[12px] leading-relaxed text-foreground-600">Choose a meeting type to view its Quality tickets and reviews.</p>
          </div>
          <RecordingButton variant="icon" type="button" aria-label="Close meeting types" onClick={onClose} className="rounded-md p-1.5 text-foreground-500 hover:bg-background-100 hover:text-foreground-900">
            <i className="ri-close-line text-lg" aria-hidden="true" />
          </RecordingButton>
        </div>

        {ticketState?.key === idsKey && ticketState.error && <p role="alert" className="mt-4 rounded-lg bg-amber-50 p-3 text-xs text-amber-900">Quality ticket counts are unavailable. {ticketState.error} <RecordingButton type="button" className="ml-2 font-semibold underline" onClick={() => setTicketEpoch(value => value + 1)}>Retry tickets</RecordingButton></p>}

        <div className="min-h-0 overflow-y-auto">
        {types.length ? (
          <div className="mt-5 space-y-2">
            {types.map((type) => (
              <Link
                key={type.id}
                to={qualityTicketsFormHref(type.label)}
                className="flex w-full items-center justify-between gap-4 rounded-xl border border-background-200 bg-white px-4 py-3 text-left transition-colors hover:border-primary-300 hover:bg-primary-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500"
              >
                <span className="min-w-0">
                  <span className="block truncate text-sm font-semibold text-foreground-900">{type.label}</span>
                  <span className="mt-0.5 block text-[11px] text-foreground-500">Open Quality tickets and reviews</span>
                  <span className="mt-1.5 block text-[11px] text-foreground-600">
                    {ticketState?.key === idsKey && ticketState.error ? 'Ticket count unavailable' : !tickets ? 'Loading Quality tickets…' : ticketCountLabel(type.ids, tickets)}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-2 text-xs font-semibold text-primary-700">
                  {plural(type.count, 'audit')}
                  <i className="ri-arrow-right-line" aria-hidden="true" />
                </span>
              </Link>
            ))}
          </div>
        ) : (
          <p className="mt-5 rounded-lg bg-background-100 p-4 text-sm text-foreground-600">No completed audits match the current filters.</p>
        )}
        </div>
      </section>
    </div>
  );
}
