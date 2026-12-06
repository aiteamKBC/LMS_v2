// Wording for the Monthly Learner Emails report. Kept in one place because the
// words carry the data-correctness rules: "Accepted by Gmail" (not delivered),
// "recorded open" (not read), "current" (not historical).
import { formatSystemTimestamp } from '@/lib/format';
import type {
  CampaignStatus, DeliveryOutcome, IdentitySource, LearnerType, OpenState, TrackingState,
} from '@/api/monthlyLearnerEmails';

export type Tone = 'ok' | 'bad' | 'warn' | 'neutral';

export const STATUS_LABEL: Record<DeliveryOutcome, string> = {
  sent: 'Accepted by Gmail',
  retry_scheduled: 'Failed - retry scheduled',
  failed: 'Failed (final)',
  uncertain: 'Uncertain (not retried)',
  skipped: 'Skipped',
  pending: 'Pending',
  processing: 'Processing',
};

export const STATUS_TONE: Record<DeliveryOutcome, Tone> = {
  sent: 'ok',
  retry_scheduled: 'warn',
  failed: 'bad',
  uncertain: 'warn',
  skipped: 'neutral',
  pending: 'neutral',
  processing: 'warn',
};

export const OPEN_LABEL: Record<OpenState, string> = {
  opened: 'Opened',
  not_opened: 'No recorded open',
  not_tracked: 'Not tracked',
  not_applicable: 'Not sent',
};

export const OPEN_TONE: Record<OpenState, Tone> = {
  opened: 'ok',
  not_opened: 'neutral',
  not_tracked: 'warn',
  not_applicable: 'neutral',
};

export const IDENTITY_LABEL: Record<IdentitySource, string> = {
  learners: 'Canonical learner',
  legacy_mapped: 'Legacy (mapped)',
  legacy_unmapped: 'Legacy (unmapped)',
};

export const LEARNER_TYPE_LABEL: Record<LearnerType, string> = {
  apprenticeship: 'Apprenticeship',
  commercial: 'Commercial',
  unknown: 'Not set',
};

export const CAMPAIGN_STATUS: Record<CampaignStatus, { label: string; tone: Tone; detail: string }> = {
  no_data: { label: 'No campaign data', tone: 'neutral', detail: 'No deliveries are recorded for this month.' },
  initialised: { label: 'Initialised', tone: 'neutral', detail: 'The campaign batch exists but no deliveries are recorded yet.' },
  in_progress: { label: 'In progress', tone: 'warn', detail: 'Some deliveries are pending, being processed or have a retry scheduled.' },
  needs_review: { label: 'Needs review', tone: 'warn', detail: 'Some deliveries have an uncertain outcome; these are not retried automatically.' },
  completed_with_failures: { label: 'Completed with failures', tone: 'bad', detail: 'Every delivery has an outcome; some failed after their last attempt.' },
  completed: { label: 'Completed', tone: 'ok', detail: 'Every delivery has an outcome and none failed.' },
};

export const TRACKING_LABEL: Record<TrackingState, string> = {
  tracked: 'Tracked',
  partial: 'Partially tracked',
  not_tracked: 'Not tracked',
  no_sent: 'Nothing sent',
};

/** "2026-12" -> "Dec 2026", independent of the viewer's time zone. */
export function monthLabel(month: string | null | undefined, style: 'short' | 'long' = 'short'): string {
  if (!month) return '—';
  const match = /^(\d{4})-(\d{2})$/.exec(month);
  if (!match) return month;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, 1));
  return new Intl.DateTimeFormat('en-GB', { month: style, year: 'numeric', timeZone: 'UTC' }).format(date);
}

/** An instant in the business time zone (Europe/London). */
export function dateTime(value: string | null | undefined): string {
  if (!value) return '—';
  return formatSystemTimestamp(value, {
    day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  }) || '—';
}

export function percent(value: number | null | undefined): string {
  return value == null ? '—' : `${value.toFixed(1)}%`;
}

export function count(value: number | null | undefined): string {
  return value == null ? '—' : value.toLocaleString('en-GB');
}
