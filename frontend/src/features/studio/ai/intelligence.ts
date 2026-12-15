import registry from './intelligenceIntents.json';
import { STUDIO_NAVIGATION } from '../shared/navigation';
import { studioBasePath } from '../learning/model';
import { learnerHref } from '@/lib/learnerRoutes';
import { fetchMonthlySubmission, fetchMonthlySubmissionDates } from '@/api/monthlySubmission';
import { readStatuses } from '../assignments/useStudioAssignmentPlan';
import { assignmentToday, groupMonthlyAssignments, statusLabels } from '@/pages/learner/monthly-submission/model';
import type { LearnerKind } from '@/api/learnerDetail';

// The backend makes the final routing and permission decision. This only
// prevents general platform guidance from swallowing a personal question.
export function intelligenceTopics(text: string): string[] {
  if (/^(?:please )?(?:what (?:is|are|does) (?:an? |the )?(?:otjh?|ksbs?|kpi)|define |explain (?:an? |the )?(?:otjh?|ksb|kpi))/i.test(text)
    && !/\b(my|mine|achieved|completed)\b/i.test(text)) return [];
  if (/\b(?:how (?:do|can|to)|where (?:is|are|can|do)|what is (?:a|the) monthly)\b/i.test(text)
    && !/\b(?:many|much|eligible|status|remaining|missing|achieved)\b/i.test(text)) return [];
  if (!/\b(?:my|me|i|have|am|current|this|last|next|status|eligible|achieved|completed|incomplete|remaining|outstanding|assigned|upcoming|target|targets|progress|variance|hours|how many|how much|recommend|monthly|\d{4})\b/i.test(text)) return [];
  return registry.filter(row => new RegExp(row.pattern, 'i').test(text)).map(row => row.id);
}

export const intelligenceDestinations = ['home', 'calendar', 'reminders', 'learning-record', 'assignments', 'monthly-logs'] as const;
export type IntelligenceDestination = typeof intelligenceDestinations[number];
export const destinationLabel = (id: IntelligenceDestination) => id === 'monthly-logs' ? 'Monthly Logs' : STUDIO_NAVIGATION.find(item => item.id === id)?.label ?? '';
export function intelligenceDestination(id: string, identity: { kind: string; id: string }): string | null {
  if (!intelligenceDestinations.some(value => value === id) || !['commercial', 'apprenticeship'].includes(identity.kind) || !/^\d+$/.test(identity.id)) return null;
  if (id === 'monthly-logs') return learnerHref('monthly-logs', identity.kind, identity.id);
  const item = STUDIO_NAVIGATION.find(value => value.id === id);
  return item ? studioBasePath() + item.to.slice('/studio'.length) : null;
}

/** Reuse Monthly Submission's exact grouping and saved-status selectors.
 * These three existing reads contain assignment metadata only, never a full
 * Training Plan or a document. No model receives their results.
 */
export async function monthlySubmissionAnswer(identity: { kind: string; id: string }, text: string, signal: AbortSignal) {
  if (!['commercial', 'apprenticeship'].includes(identity.kind)) throw new Error('A verified learner is required.');
  const started = performance.now();
  const current = assignmentToday().slice(0, 7);
  const explicit = text.match(/\b\d{4}-\d{2}\b/g)?.at(-1);
  const date = new Date(`${current}-01T12:00:00Z`);
  if (/last month/i.test(text)) date.setUTCMonth(date.getUTCMonth() - 1);
  if (/next month/i.test(text)) date.setUTCMonth(date.getUTCMonth() + 1);
  const month = explicit ?? date.toISOString().slice(0, 7);
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) throw new Error('Please specify a valid month as YYYY-MM.');
  if (!explicit && /\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b/i.test(text)) throw new Error('Please specify the reporting month as YYYY-MM.');
  const kind = identity.kind as LearnerKind;
  const [source, dates, saved] = await Promise.all([
    fetchMonthlySubmission(kind, identity.id, signal),
    fetchMonthlySubmissionDates(kind, identity.id, { signal, revalidate: true }),
    readStatuses(kind, identity.id, signal),
  ]);
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  const groups = groupMonthlyAssignments(source, dates, null, saved.statuses, saved.submissionCounts);
  const group = groups.find(row => row.month === month);
  const lines = group ? [`Monthly Submission for ${month}:`, ...group.assignments.slice(0, 8).map(row =>
    `${row.title}: ${statusLabels[row.status] || 'Status unavailable'}. ${row.awaitingBrief ? 'Awaiting assignment brief.' : row.action + '.'}`)]
    : [`No scheduled monthly assignment was found for ${month}. This does not mean all monthly requirements are complete.`];
  if (groups.some(row => !row.month)) lines.push('Some assignments have no verified reporting month. Check Monthly Submission for these.');
  if ((group?.assignments.length ?? 0) > 8) lines.push('Showing the first eight assignments.');
  lines.push(month === current ? 'Open Assignments to review or continue. I have not changed or submitted any work.' : 'Studio Assignments opens the current month; use Monthly Submission in Tab View to review other months.');
  return { text: lines.join('\n'), destinations: ['assignments'] as IntelligenceDestination[],
    metrics: { providerRequests: 0, inputTokens: 0, outputTokens: 0, httpReads: 3, completionMs: performance.now() - started } };
}
