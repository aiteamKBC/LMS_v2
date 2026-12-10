// ============================================================================
// Monthly Learner Emails — read-only reporting client
//
// Talks to /login_api/admin/monthly-learner-emails/* (backend/login/
// monthly_email_analytics.py), gated on the `admin` (Super Admin) role. n8n
// owns sending, open tracking and unsubscribes; these endpoints only read.
//
// Metrics that the data cannot support are `null`, never 0: a December 2026
// campaign that had no open tracking has "not tracked" opens, not zero opens.
// ============================================================================

const BASE = '/login_api/admin/monthly-learner-emails';

export type DeliveryStatus = 'sent' | 'failed' | 'uncertain' | 'skipped' | 'pending' | 'processing';
/**
 * Reporting outcome of a delivery. Identical to the stored status, except that
 * a `failed` row with a next attempt scheduled and fewer than 3 attempts is a
 * `retry_scheduled` (n8n retries Gmail 429s), not a final failure.
 */
export type DeliveryOutcome = DeliveryStatus | 'retry_scheduled';
export type IdentitySource = 'learners' | 'legacy_mapped' | 'legacy_unmapped';
export type LearnerType = 'apprenticeship' | 'commercial' | 'unknown';
export type OpenState = 'opened' | 'not_opened' | 'not_tracked' | 'not_applicable';
export type TrackingState = 'tracked' | 'partial' | 'not_tracked' | 'no_sent';
export type CampaignStatus =
  | 'no_data' | 'initialised' | 'in_progress' | 'needs_review' | 'completed_with_failures' | 'completed';

export interface NamedRef { id: string; name: string | null }

export interface CampaignMetrics {
  recipients: number;
  sent: number;
  /** Final failures only; scheduled retries are in `retryScheduled`. */
  failed: number;
  retryScheduled: number;
  uncertain: number;
  skipped: number;
  pending: number;
  processing: number;
  mapped: number;
  unmapped: number;
  retried: number;
  sendSuccessRate: number | null;
  trackingState: TrackingState;
  trackedSent: number | null;
  untrackedSent: number | null;
  uniqueOpened: number | null;
  uniqueOpenRate: number | null;
  totalOpens: number | null;
  recipientsCurrentlyUnsubscribed: number;
  lastSentAt: string | null;
  lastOpenedAt: string | null;
}

export interface TrendPoint {
  month: string;
  recipients: number;
  sent: number;
  failed: number;
  retryScheduled: number;
  uncertain: number;
  sendSuccessRate: number | null;
  trackingState: TrackingState;
  trackedSent: number | null;
  uniqueOpened: number | null;
  uniqueOpenRate: number | null;
}

export interface FunnelStage { key: string; label: string; value: number | null }

export interface ProgrammeRow {
  key: string;
  name: string;
  recipients: number;
  sent: number;
  sendSuccessRate: number | null;
  trackedSent: number | null;
  uniqueOpened: number | null;
  uniqueOpenRate: number | null;
}

export interface FilterOptions {
  programmes: { id: string; name: string }[];
  cohorts: { id: string; name: string }[];
  learnerTypes: LearnerType[];
  statuses: DeliveryOutcome[];
  identitySources: IdentitySource[];
}

export interface OverviewResponse {
  months: string[];
  month: string | null;
  campaignStatus: CampaignStatus;
  batchInitialisedAt: string | null;
  metrics: CampaignMetrics | null;
  currentUnsubscribes: number;
  trends: TrendPoint[];
  funnel: FunnelStage[] | null;
  programmes: ProgrammeRow[];
  filterOptions: FilterOptions;
  dataUpdatedAt: string | null;
  generatedAt: string;
}

export interface DeliveryRow {
  deliveryId: number;
  campaignMonth: string;
  learnerId: number | null;
  learnerName: string | null;
  identitySource: IdentitySource;
  recipientEmail: string;
  programme: NamedRef | null;
  cohort: NamedRef | null;
  learnerType: LearnerType | null;
  status: DeliveryStatus;
  outcome: DeliveryOutcome;
  /** Only for `retry_scheduled`. */
  nextAttemptAt: string | null;
  sentAt: string | null;
  attemptCount: number;
  openState: OpenState;
  firstOpenedAt: string | null;
  lastOpenedAt: string | null;
  openCount: number | null;
  currentlyUnsubscribed: boolean;
}

export interface Paged<T> { count: number; page: number; pageSize: number; results: T[]; generatedAt: string }

export interface UnsubscribeRow {
  learnerId: number | null;
  learnerName: string | null;
  identitySource: IdentitySource;
  email: string;
  unsubscribedAt: string;
  programme: NamedRef | null;
  cohort: NamedRef | null;
  learnerType: LearnerType | null;
}

export interface UnsubscribesResponse extends Paged<UnsubscribeRow> {
  totalCurrent: number;
  unmappedCurrent: number;
  trend: { month: string; count: number }[];
}

export interface SegmentQuery {
  month?: string;
  programme?: string;
  cohort?: string;
  learnerType?: string;
  identitySource?: string;
}

export interface DeliveryQuery extends SegmentQuery {
  status?: string;
  opened?: string;
  unsubscribed?: string;
  q?: string;
  sort?: string;
  dir?: 'asc' | 'desc';
  page?: number;
  pageSize?: number;
}

export interface UnsubscribeQuery extends SegmentQuery {
  q?: string;
  sort?: string;
  dir?: 'asc' | 'desc';
  page?: number;
  pageSize?: number;
}

/** Query string without empty values, so `?status=` never reaches the API. */
export function queryString(params: object): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

async function send(url: string): Promise<Response> {
  try {
    return await fetch(url, {
      credentials: 'include',
      headers: { 'X-Requested-With': 'XMLHttpRequest' },
    });
  } catch {
    throw new Error('Could not reach the server.');
  }
}

async function errorFrom(res: Response): Promise<Error> {
  const text = await res.text();
  try {
    const payload = JSON.parse(text) as { error?: string };
    if (payload?.error) return new Error(payload.error);
  } catch { /* not JSON */ }
  return new Error(`Request failed (${res.status}).`);
}

async function getJson<T>(url: string): Promise<T> {
  const res = await send(url);
  if (!res.ok) throw await errorFrom(res);
  return res.json() as Promise<T>;
}

export function fetchMonthlyEmailOverview(query: SegmentQuery = {}): Promise<OverviewResponse> {
  return getJson<OverviewResponse>(`${BASE}/overview/${queryString(query)}`);
}

export function fetchMonthlyEmailDeliveries(query: DeliveryQuery = {}): Promise<Paged<DeliveryRow>> {
  return getJson<Paged<DeliveryRow>>(`${BASE}/deliveries/${queryString(query)}`);
}

export function fetchMonthlyEmailUnsubscribes(query: UnsubscribeQuery = {}): Promise<UnsubscribesResponse> {
  return getJson<UnsubscribesResponse>(`${BASE}/unsubscribes/${queryString(query)}`);
}

/**
 * Download the complete filtered result set as CSV. The server builds the file
 * (with formula-injection protection) from the same filters as the table, not
 * from the visible page, and enforces the Super Admin gate and the row limit.
 */
async function downloadCsv(path: string, query: object, fallbackName: string): Promise<void> {
  const { page: _page, pageSize: _pageSize, ...filters } = query as { page?: number; pageSize?: number };
  const res = await send(`${BASE}/${path}/${queryString(filters)}`);
  if (!res.ok) throw await errorFrom(res);
  const blob = await res.blob();
  const disposition = res.headers.get('content-disposition') || '';
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] || fallbackName;
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

export function exportMonthlyEmailDeliveries(query: DeliveryQuery): Promise<void> {
  return downloadCsv('deliveries/export', query, 'monthly-learner-email-deliveries.csv');
}

export function exportMonthlyEmailUnsubscribes(query: UnsubscribeQuery): Promise<void> {
  return downloadCsv('unsubscribes/export', query, 'monthly-learner-email-unsubscribes-current.csv');
}
