import { useEffect, useState } from 'react';
import { qualityReviewTickets } from '@/api/coachingQualityReviews';
import type { FeedbackQualityTicket } from '@/api/feedback';
import type { QualityRecord } from "@/types/qms";
import CompletedAuditRecords from './CompletedAuditRecords';

interface MeetingTypesModalProps {
  records: QualityRecord[];
  onClose: () => void;
  onReviewSaved?: () => void;
}

function meetingTypeLabel(record: QualityRecord) {
  const value = `${record.formName} ${record.formId}`.toLowerCase();
  if (value.includes("monthly coaching") || value.includes("mcm")) return "Monthly Coaching";
  if (/progress review|\bpr\b/i.test(value)) return "Progress Review";
  if (value.includes("gateway")) return "Gateway Review";
  if (value.includes("epa")) return "EPA Review";
  return record.formName;
}

export default function MeetingTypesModal({ records, onClose, onReviewSaved }: MeetingTypesModalProps) {
  const [selectedType, setSelectedType] = useState<string | null>(null);
  const [ticketEpoch, setTicketEpoch] = useState(0);
  const idsKey = records.filter(record => record.category === 'Quality Audit' && record.reviewStatus === 'completed')
    .map(record => record.id).sort().join(',');
  const [ticketState, setTicketState] = useState<{ key: string; tickets: Record<string, FeedbackQualityTicket>; error: string } | null>(null);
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
  const types = [...records
    .filter((record) => record.category === "Quality Audit" && record.reviewStatus === 'completed')
    .reduce((map, record) => {
      const current = map.get(record.formId) ?? { id: record.formId, label: meetingTypeLabel(record), count: 0, ids: [] as string[] };
      current.count += 1;
      current.ids.push(record.id);
      map.set(record.formId, current);
      return map;
    }, new Map<string, { id: string; label: string; count: number; ids: string[] }>())]
    .map(([, value]) => value)
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
  const active = types.find(type => type.id === selectedType);
  const activeRecords = active ? records.filter(record => record.formId === active.id && record.category === 'Quality Audit' && record.reviewStatus === 'completed')
    .sort((a, b) => b.assessedOn.localeCompare(a.assessedOn)) : [];

  return (
    <div className="fixed inset-0 z-[90] flex items-center justify-center bg-foreground-950/35 p-2 sm:p-4" role="presentation" onMouseDown={onClose}>
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="meeting-types-title"
        className={`flex max-h-[90dvh] w-full flex-col rounded-2xl border border-background-200 bg-background-50 p-5 shadow-xl ${active ? 'max-w-[1400px]' : 'max-w-xl'}`}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="font-label text-[10.5px] font-semibold uppercase tracking-[0.12em] text-primary-700">Completed audits</p>
            <h2 id="meeting-types-title" className="mt-1 font-heading text-lg font-semibold text-foreground-950">{active?.label || 'Meeting types'}</h2>
            <p className="mt-1 text-[12px] leading-relaxed text-foreground-600">{active ? 'Saved Quality forms and their linked Quality tickets.' : 'Choose a meeting type to view its completed Quality audits.'}</p>
          </div>
          <button type="button" aria-label="Close meeting types" onClick={onClose} className="rounded-md p-1.5 text-foreground-500 hover:bg-background-100 hover:text-foreground-900">
            <i className="ri-close-line text-lg" aria-hidden="true" />
          </button>
        </div>

        {active && <button type="button" className="mt-4 self-start text-xs font-semibold text-primary-700 underline" onClick={() => setSelectedType(null)}>← Meeting types</button>}
        {ticketState?.key === idsKey && ticketState.error && <p role="alert" className="mt-4 rounded-lg bg-amber-50 p-3 text-xs text-amber-900">Quality ticket counts are unavailable. {ticketState.error} <button type="button" className="ml-2 font-semibold underline" onClick={() => setTicketEpoch(value => value + 1)}>Retry tickets</button></p>}

        <div className="min-h-0 overflow-y-auto">
        {active ? <CompletedAuditRecords key={active.id} records={activeRecords} tickets={tickets} ticketUnavailable={Boolean(ticketState?.key === idsKey && ticketState.error)}
          onTicketSaved={(id, ticket) => setTicketState(current => current?.key === idsKey ? { ...current, tickets: { ...current.tickets, [id]: ticket } } : current)}
          onReviewSaved={() => { setTicketEpoch(value => value + 1); onReviewSaved?.(); }} /> : types.length ? (
          <div className="mt-5 space-y-2">
            {types.map((type) => (
              <button
                key={type.id}
                type="button"
                onClick={() => setSelectedType(type.id)}
                className="flex w-full items-center justify-between gap-4 rounded-xl border border-background-200 bg-white px-4 py-3 text-left transition-colors hover:border-primary-300 hover:bg-primary-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-500"
              >
                <span className="min-w-0">
                  <span className="block truncate text-sm font-semibold text-foreground-900">{type.label}</span>
                  <span className="mt-0.5 block text-[11px] text-foreground-500">Open saved audit records</span>
                  <span className="mt-1.5 block text-[11px] text-foreground-600">
                    {ticketState?.key === idsKey && ticketState.error ? 'Ticket count unavailable' : !tickets ? 'Loading Quality tickets…' : (() => {
                      const linked = type.ids.map(id => tickets[id]).filter((item): item is FeedbackQualityTicket => Boolean(item));
                      const pending = linked.filter(item => item.automationPending).length;
                      const closed = linked.filter(item => ['closed', 'resolved'].includes(item.status.toLowerCase())).length;
                      return `${linked.length - closed - pending} open · ${closed} closed${pending ? ` · ${pending} syncing` : ''} Quality tickets`;
                    })()}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-2 text-xs font-semibold text-primary-700">
                  {type.count} audits
                  <i className="ri-arrow-right-line" aria-hidden="true" />
                </span>
              </button>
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
