import { learningFetch } from '@/lib/personalLearning';
import { coachFetch } from '@/lib/coachFetch';
import { createCachedResource } from './cachedRequest';
import { withCallerSignal } from './learnerRead';
import type { FeedbackQualityTicket, FeedbackQualityTicketAction } from './feedback';

export type Rating = '' | 'gold' | 'green' | 'amber' | 'red' | 'na';
export type QualityReviewType = string;
export type QualityFieldType = 'rating' | 'text' | 'textarea' | 'boolean' | 'single_choice' | 'checklist' | 'date' | 'number' | 'image' | 'file';
export interface QualityField { id: string; text: string; type?: QualityFieldType; required?: boolean; options?: string[]; help?: string; allowNa?: boolean; descriptors?: Partial<Record<Exclude<Rating, ''>, string>> }
export interface QualityFormCard { reviewType: string; title: string; group: string; published: boolean; revision: number; legacy: boolean }
export interface QualityEvidenceFile { id: string; section: string; filename: string; size: number; contentType: string; hasPreview: boolean }
export type QualityAnswer = string | number | boolean | null | string[];
export interface QualityTemplate {
  id: string; title: string; purpose?: string; version?: number; actionsTitle?: string; reviewType?: QualityReviewType; ratings: Record<Exclude<Rating, ''>, string>;
  sections: { id: string; title: string; screenshots: boolean; criteria: QualityField[] }[];
}
export interface QualityTemplateState { id: string; reviewType?: QualityReviewType; revision: number; draft: QualityTemplate; published: QualityTemplate; publishedAt: string | null; updatedAt: string | null }
export interface QualityForm {
  header: { employer: string; programme: string; activityDate: string; startDate: string; endDate: string };
  criteria: Record<string, { rating: Rating; evidence: string }>;
  actions: { action: string; outcome: string; supportedBy: string; dueDate: string }[];
  images: Record<string, string[]>; sources: string[];
  answers?: Record<string, QualityAnswer>;
  attachments?: Record<string, string[]>;
}
export interface QualityReview {
  id: string; version: number; templateId: string; identity: string; reviewType?: QualityReviewType | ''; status: 'draft' | 'completed'; form: QualityForm;
  coach: { email: string; name: string }; learner: { id: string; name: string; email?: string } | null;
  scope?: 'teaching';
  lecture?: { moduleId: string; seriesId: string; occurrenceId: string; tutorKey: string; programme: string; cohort: string; group: string };
  meeting: { eventId: string; onlineMeetingId?: string; startsAt: string; endsAt: string; title: string };
  reviewer: { id: string; name: string; email: string }; updatedAt: string; updatedBy: string;
  definition?: QualityTemplate;
  evidenceFiles?: QualityEvidenceFile[];
  document?: { state: 'ready' | 'failed'; version: number; message?: string } | null;
  ticketSync?: 'synced' | 'pending' | 'failed' | null;
}
export interface QualityContext {
  template: QualityTemplate; learners: { id: string; name: string }[]; review: QualityReview | null;
  snapshot: Pick<QualityReview, 'coach' | 'meeting' | 'reviewType' | 'lecture' | 'scope'> & { learner: QualityReview['learner'] };
  observer: QualityReview['reviewer'];
}
export interface QualitySummary {
  reviewerName?: string;
  id: string; coachEmail: string; coachName: string; learnerId: string | null; learnerName: string;
  startsAt: string; status: 'draft' | 'completed'; version: number; updatedAt: string; title: string; actionCount: number;
  pdfVersion?: number | null; reviewType?: QualityReviewType | ''; formTitle?: string | null;
  ratingCounts?: { gold: number; green: number; amber: number; red: number; na: number } | null;
}
export interface ReviewList { reviews: QualitySummary[]; coaches: { email: string; name: string }[]; nextOffset: number | null }
export interface MeetingQualityCheck { id: string; learnerId: string | null; learnerName: string; reviewerName?: string; reviewType?: QualityReviewType | ''; formTitle?: string | null; status: string; version: number; pdfVersion: number | null; updatedAt: string }
export interface CoachEffectivenessReview {
  id: string; coachEmail: string; coachName: string; startsAt: string; meetingKey: string;
  formKey: string; formTitle: string;
  criteria: { id: string; label: string; rating: 'gold' | 'green' | 'amber' | 'red' }[];
}
const base = '/coach_api/coaching-recordings/quality';
export class QualityReviewError extends Error {
  status: number;
  code?: string;
  constructor(message: string, status: number, code?: string) { super(message); this.status = status; this.code = code; }
}
async function request<T>(url: string, init: RequestInit = {}, timeoutMs = 20000): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await (init.method ? coachFetch : learningFetch)(url, { ...init, credentials: 'include', cache: 'no-store', signal: controller.signal });
    const value = await response.json() as { error?: string; code?: string };
    if (!response.ok) throw new QualityReviewError(value.error || 'The quality review could not be loaded or saved.', response.status, value.code);
    return value as T;
  } catch (error) {
    if (controller.signal.aborted) throw new QualityReviewError('The quality data request took too long. Please retry.', 503, 'timeout');
    throw error;
  } finally { clearTimeout(timer); }
}
const reads = createCachedResource<unknown>('coaching-quality-reviews', url => request(url), 15000, 16);
const overviewReads = createCachedResource<unknown>('coaching-quality-overview', url => request(url, {}, 45000), 15000, 16);
export function invalidateQualityReviews() { reads.invalidate(); overviewReads.invalidate(); }
async function read<T>(url: string, signal?: AbortSignal): Promise<T> {
  return await withCallerSignal(reads.read(url), signal) as T;
}
export function qualityForms(signal?: AbortSignal, editing = false, includeDefinitions = false) {
  const params = new URLSearchParams();
  if (editing) params.set('editing', '1');
  if (includeDefinitions) params.set('includeDefinitions', '1');
  const query = params.toString();
  return read<{ forms: QualityFormCard[]; templates?: Record<string, QualityTemplateState> }>(`${base}/forms${query ? `?${query}` : ''}`, signal);
}
export function overviewQualityForms(signal?: AbortSignal) {
  return withCallerSignal(overviewReads.read(`${base}/forms?includeDefinitions=1`) as Promise<{
    forms: QualityFormCard[]; templates: Record<string, QualityTemplateState>;
  }>, signal);
}
export async function createQualityForm(title: string, requestId: string) {
  const result = await request<{ template: QualityTemplateState }>(`${base}/forms`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, requestId }) });
  invalidateQualityReviews(); return result.template;
}
export function uploadQualityEvidence(reviewId: string, section: string, file: File) {
  const data = new FormData(); data.set('section', section); data.set('file', file);
  return request<QualityEvidenceFile>(`${base}/reviews/${encodeURIComponent(reviewId)}/files`, { method: 'POST', body: data });
}
export const qualityEvidenceFileUrl = (reviewId: string, id: string, preview = false) => `${base}/reviews/${encodeURIComponent(reviewId)}/files/${encodeURIComponent(id)}${preview ? '?preview=1' : ''}`;
export function qualityDefinition(signal?: AbortSignal, reviewType?: QualityReviewType) {
  return read<{ template: QualityTemplateState; fieldTypes: QualityFieldType[] }>(`${base}/form${reviewType ? `?reviewType=${reviewType}` : ''}`, signal);
}
export async function saveQualityDefinition(payload: { definition: QualityTemplate; expectedRevision: number; requestId: string; publish: boolean }) {
  const result = await request<{ template: QualityTemplateState }>(`${base}/form${payload.definition.reviewType ? `?reviewType=${payload.definition.reviewType}` : ''}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  invalidateQualityReviews(); return result.template;
}
export function qualityContext(eventKey: string, reference?: string, learnerId = '', signal?: AbortSignal, reviewType?: QualityReviewType, titleType?: QualityReviewType): Promise<QualityContext> {
  const params = new URLSearchParams({ eventKey, learnerId });
  if (reference) params.set('reference', reference);
  if (reviewType) params.set('reviewType', reviewType);
  else if (titleType) params.set('titleType', titleType);
  return read(`${base}/context?${params}`, signal);
}
export function qualityReview(id: string, signal?: AbortSignal, reviewType?: QualityReviewType) {
  return read<{ review: QualityReview; reviewType?: QualityReviewType | ''; template: QualityTemplate }>(`${base}/reviews/${encodeURIComponent(id)}${reviewType ? `?reviewType=${reviewType}` : ''}`, signal);
}
export function meetingQualityChecks(meetingId: string, signal?: AbortSignal, offset = 0) {
  return read<{ reviews: MeetingQualityCheck[]; nextOffset?: number | null }>(`${base}/reviews?${new URLSearchParams({ meetingId, offset: String(offset) })}`, signal);
}
export function qualityReviews(filters: { start: string; end: string; coachEmail: string; status: string; timeZone: string; search: string; reviewType?: string; pdf?: string }, offset = 0, signal?: AbortSignal) {
  return read<ReviewList>(`${base}/reviews?${new URLSearchParams({ ...filters, offset: String(offset) })}`, signal);
}
export function overviewQualityReviews(filters: { start: string; end: string; coachEmail: string; status: string; timeZone: string; search: string }, offset = 0, signal?: AbortSignal) {
  return withCallerSignal(overviewReads.read(`${base}/reviews?${new URLSearchParams({ ...filters, offset: String(offset), overview: '1', pageSize: '1000' })}`) as Promise<ReviewList>, signal);
}
export async function coachEffectivenessReviews(signal?: AbortSignal): Promise<CoachEffectivenessReview[]> {
  const reviews: CoachEffectivenessReview[] = [];
  let offset = 0;
  while (true) {
    const page = await read<{ reviews: CoachEffectivenessReview[]; nextOffset: number | null }>(`${base}/effectiveness?offset=${offset}&pageSize=500`, signal);
    reviews.push(...page.reviews);
    if (page.nextOffset === null) return reviews;
    if (page.nextOffset <= offset || page.nextOffset > 100000) throw new QualityReviewError('The quality review history is too large to load.', 503);
    offset = page.nextOffset;
  }
}
/** A saved Quality review's ticket plus review facts that never change the ticket. */
export type QualityReviewTicket = FeedbackQualityTicket & {
  /** The Ticketing copy could not be read; other tickets still load. */
  unavailable?: boolean; error?: string;
  /** The review's current status; a ticket stays visible if it was saved back to draft. */
  reviewStatus?: 'draft' | 'completed' | null;
  /** The review currently has no Red rating (Amber may remain); the ticket is not closed automatically. */
  redCleared?: boolean;
  /** The audit no longer has either a Red or Amber rating; ticket closure is still manual. */
  concernCleared?: boolean;
};
export type QualityTicketBucket = 'open' | 'closed' | 'pending' | 'unavailable' | 'none';
export interface QualityReviewTicketListItem {
  reviewId: string; formTitle: string; coachName: string; learnerName: string;
  meetingStartsAt: string | null; requestedAt: string; ticket: QualityReviewTicket;
}
/** One shared classification so dialog rows and table chips always agree. */
export function qualityTicketBucket(ticket?: QualityReviewTicket | null): QualityTicketBucket {
  if (!ticket) return 'none';
  if (ticket.unavailable || ticket.status.toLowerCase() === 'unavailable') return 'unavailable';
  if (ticket.automationPending) return 'pending';
  return ['closed', 'resolved'].includes(ticket.status.toLowerCase()) ? 'closed' : 'open';
}
// 100 UUIDs keep each query string near 4 KB, well under common 8 KB request-line limits.
export const QUALITY_TICKET_BATCH = 100;
export async function allQualityReviewTickets(signal?: AbortSignal): Promise<QualityReviewTicketListItem[]> {
  const tickets: QualityReviewTicketListItem[] = [];
  let offset = 0;
  while (true) {
    const page = await withCallerSignal(request<{ tickets: QualityReviewTicketListItem[]; nextOffset: number | null }>(
      `${base}/tickets?${new URLSearchParams({ index: '1', offset: String(offset), pageSize: '500' })}`), signal);
    tickets.push(...page.tickets);
    if (page.nextOffset === null) return tickets;
    if (page.nextOffset <= offset || page.nextOffset > 100000) throw new QualityReviewError('The quality ticket history is too large to load.', 503);
    offset = page.nextOffset;
  }
}
export async function qualityReviewTickets(ids: string[]) {
  const tickets: Record<string, QualityReviewTicket> = {};
  // Bounded parallel reads remove a network round trip for each additional batch.
  for (let index = 0; index < ids.length; index += QUALITY_TICKET_BATCH * 3) {
    const pages = await Promise.all(Array.from({ length: Math.min(3, Math.ceil((ids.length - index) / QUALITY_TICKET_BATCH)) }, (_, page) =>
      request<{ tickets: Record<string, QualityReviewTicket> }>(`${base}/tickets?${new URLSearchParams({
        reviews: ids.slice(index + page * QUALITY_TICKET_BATCH, index + (page + 1) * QUALITY_TICKET_BATCH).join(','),
      })}`)));
    pages.forEach(page => Object.assign(tickets, page.tickets));
  }
  return tickets;
}
/** `canWrite`: this viewer is the assignee or an admin, so may add notes and attachments. */
export const qualityReviewTicketDetail = (id: string) =>
  request<{ ticket: QualityReviewTicket | null; assignees: { id: number; name: string }[]; canWrite?: boolean }>(`${base}/tickets/${encodeURIComponent(id)}`);
export const updateQualityReviewTicket = (id: string, payload: FeedbackQualityTicketAction & { requestId: string; expectedVersion: string }) =>
  request<{ ticket: QualityReviewTicket; canWrite?: boolean }>(`${base}/tickets/${encodeURIComponent(id)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  });
/** Attach one evidence file to a Quality ticket (assignee or admin only; 25 MB). */
export function uploadQualityReviewTicketFile(id: string, file: File) {
  const data = new FormData(); data.set('file', file);
  return request<{ ticket: QualityReviewTicket; canWrite?: boolean }>(`${base}/tickets/${encodeURIComponent(id)}/files`, { method: 'POST', body: data }, 120000);
}
export async function saveQualityReview(payload: { learnerId?: string; expectedVersion: number; requestId: string; status: string; form: QualityForm; templateVersion?: number; reviewType?: QualityReviewType },
  id?: string, eventKey = '', reference?: string) {
  const params = new URLSearchParams({ eventKey });
  if (reference) params.set('reference', reference);
  const result = await request<{ review: QualityReview; document?: QualityReview['document']; ticketSync?: QualityReview['ticketSync'] }>(`${base}/reviews${id ? `/${encodeURIComponent(id)}` : `?${params}`}`,
    { method: id ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  invalidateQualityReviews();
  return { ...result.review, ...(result.document ? { document: result.document } : {}), ticketSync: result.ticketSync ?? null };
}
export async function uploadQualityImage(reviewId: string, section: string, image: File) {
  const data = new FormData(); data.set('section', section); data.set('image', image);
  return request<{ id: string }>(`${base}/reviews/${encodeURIComponent(reviewId)}/images`, { method: 'POST', body: data });
}
export const qualityImageUrl = (reviewId: string, imageId: string) => `${base}/reviews/${encodeURIComponent(reviewId)}/images/${encodeURIComponent(imageId)}`;
const pdfs = createCachedResource<Blob>('coaching-quality-pdfs', async url => {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 30000);
  try {
    const response = await learningFetch(url, { credentials: 'include', cache: 'no-store', signal: controller.signal });
    if (!response.ok || !response.headers.get('Content-Type')?.startsWith('application/pdf')) throw new Error('The saved review PDF is not available. Save a completed review and retry.');
    const blob = await response.blob();
    if (blob.size > 20 * 1024 * 1024 || await blob.slice(0, 5).text() !== '%PDF-') throw new Error('The service did not return a valid PDF.');
    return blob;
  } finally { clearTimeout(timer); }
}, 30000, 3);
export function qualityPdf(review: QualityReview) { return attachedQualityPdf(review.id, review.version); }
export function attachedQualityPdf(reviewId: string, version: number) { return pdfs.read(`${base}/reviews/${encodeURIComponent(reviewId)}/documents/${version}`); }
