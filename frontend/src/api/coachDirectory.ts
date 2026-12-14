/**
 * The accounts that hold Coach access — `/coach_api/coaches`.
 *
 * Read by the coach workspace when an administrator opens it, to offer a card
 * per coach instead of the empty dashboard an admin would otherwise get. The
 * endpoint is admin-only: a coach has no reason to enumerate their colleagues.
 */
import { coachFetch } from '@/lib/coachFetch';

export interface DirectoryCoach {
  id: number;
  name: string;
  email: string;
  caseloadCount: number;
  activeLearnerCount: number;
  performance?: CoachPerformanceMetrics | null;
}

export interface ReviewPerformanceMetrics {
  required: number;
  completed: number;
  overdue: number;
}

export interface CoachPerformanceMetrics {
  available: boolean;
  reviewsAvailable?: boolean;
  otjhAvailable?: boolean;
  attendanceRate: number | null;
  progressReviewRate: number | null;
  pendingMarking: number;
  completedReviews: number;
  otjh: {
    onTrack: number;
    needAttention: number;
    atRisk: number;
    unavailable?: number;
  };
  progressReviews: ReviewPerformanceMetrics;
  monthlyCoaching: ReviewPerformanceMetrics;
}

export interface CoachDirectory {
  coaches: DirectoryCoach[];
  /**
   * False when the caseload database could not be reached — the coaches are
   * real, their counts are not, so the cards show no numbers rather than zeros.
   */
  caseloadCountsAvailable: boolean;
  performanceAvailable: boolean;
}

interface CoachDirectoryPayload {
  coaches?: Array<Partial<DirectoryCoach>>;
  caseloadCountsAvailable?: boolean;
  performanceAvailable?: boolean;
  message?: string;
  error?: string;
}

function toCount(value: unknown): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? Math.round(parsed) : 0;
}

function toRate(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? Math.max(0, Math.min(100, Math.round(parsed))) : null;
}

function reviewMetrics(value: unknown): ReviewPerformanceMetrics {
  const source = value && typeof value === 'object' ? value as Record<string, unknown> : {};
  return {
    required: toCount(source.required),
    completed: toCount(source.completed),
    overdue: toCount(source.overdue),
  };
}

function performanceMetrics(value: unknown): CoachPerformanceMetrics | null {
  if (!value || typeof value !== 'object') return null;
  const source = value as Record<string, unknown>;
  const otjh = source.otjh && typeof source.otjh === 'object'
    ? source.otjh as Record<string, unknown>
    : {};
  return {
    available: source.available !== false,
    reviewsAvailable: source.reviewsAvailable !== false,
    otjhAvailable: source.otjhAvailable !== false,
    attendanceRate: toRate(source.attendanceRate),
    progressReviewRate: toRate(source.progressReviewRate),
    pendingMarking: toCount(source.pendingMarking),
    completedReviews: toCount(source.completedReviews),
    otjh: {
      onTrack: toCount(otjh.onTrack),
      needAttention: toCount(otjh.needAttention),
      atRisk: toCount(otjh.atRisk),
      ...(otjh.unavailable !== undefined ? { unavailable: toCount(otjh.unavailable) } : {}),
    },
    progressReviews: reviewMetrics(source.progressReviews),
    monthlyCoaching: reviewMetrics(source.monthlyCoaching),
  };
}

export type CoachPerformanceSection = 'reviews' | 'otjh' | 'attendance';

export async function fetchCoachDirectory(signal?: AbortSignal, options: {
  includePerformance?: boolean;
  coachEmails?: string[];
  performanceSection?: CoachPerformanceSection;
} = {}): Promise<CoachDirectory> {
  const params = new URLSearchParams();
  if (options.includePerformance === false) params.set('includePerformance', '0');
  options.coachEmails?.forEach(email => params.append('coach', email));
  if (options.performanceSection) params.set('performanceSection', options.performanceSection);
  const query = params.toString();
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) throw new DOMException('The operation was aborted.', 'AbortError');
  signal?.addEventListener('abort', abort, { once: true });
  let timedOut = false;
  // Bound a stalled request; this timer never retries or starts another read.
  const timeout = window.setTimeout(() => { timedOut = true; controller.abort(); }, 60_000);
  try {
    const response = await coachFetch(`/coach_api/coaches${query ? `?${query}` : ''}`, { signal: controller.signal });
    const payload = await response.json().catch(error => {
      if (controller.signal.aborted) throw error;
      if (response.ok) throw new Error('Unable to read coach data. Refresh to try again.');
      return {};
    }) as CoachDirectoryPayload;

    if (!response.ok) {
      throw new Error(payload.message || payload.error || 'Unable to load the coach list.');
    }

    return {
      coaches: (payload.coaches || [])
        .map(coach => ({
          id: toCount(coach.id),
          name: String(coach.name || '').trim(),
          email: String(coach.email || '').trim().toLowerCase(),
          caseloadCount: toCount(coach.caseloadCount),
          activeLearnerCount: toCount(coach.activeLearnerCount),
          performance: performanceMetrics(coach.performance),
        }))
        .filter(coach => Boolean(coach.email)),
      caseloadCountsAvailable: payload.caseloadCountsAvailable !== false,
      performanceAvailable: payload.performanceAvailable !== false,
    };
  } catch (error) {
    if (timedOut) throw new Error('Coach data took too long to load. Refresh to try again.');
    throw error;
  } finally {
    window.clearTimeout(timeout);
    signal?.removeEventListener('abort', abort);
  }
}
