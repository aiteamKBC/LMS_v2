import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { intelligenceTopics, intelligenceDestination, monthlySubmissionAnswer, navigationRequest } from './intelligence';
import { fetchMonthlySubmission, fetchMonthlySubmissionDates } from '@/api/monthlySubmission';
import { readStatuses } from '../assignments/useStudioAssignmentPlan';
import { groupMonthlyAssignments, statusLabels } from '@/pages/learner/monthly-submission/model';
import { useReminderAnswer } from './useReminderAnswer';
import { StudioReminderContext, type ReminderContext } from '../reminders/context';

vi.mock('@/api/monthlySubmission', () => ({ fetchMonthlySubmission: vi.fn(), fetchMonthlySubmissionDates: vi.fn() }));
vi.mock('../assignments/useStudioAssignmentPlan', () => ({ readStatuses: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('distinguishes exact navigation from information, combined requests and assessment actions', () => {
  expect(navigationRequest('Please open Monthly Submission')).toBe('assignments');
  expect(navigationRequest('Can you open my calendar?')).toBe('calendar');
  expect(intelligenceTopics('Show me my outstanding assignments')).toContain('submission');
  expect(intelligenceTopics('Which assignments have I completed this week?')).not.toContain('submission');
  for (const text of ['Show me my outstanding assignments', 'What is my Monthly Submission status?', 'Open calendar and tell me my hours', 'Submit my assignment', 'Issue my certificate']) expect(navigationRequest(text)).toBeNull();
});

it('does not load programme statistics for a Progress Review question', () => {
  expect(intelligenceTopics('What is my Progress Review status?')).toEqual(['meetings']);
  expect(intelligenceTopics('My progress reviews')).toEqual(['meetings']);
  expect(intelligenceTopics('My Progress Review status and actual hours')).toEqual(expect.arrayContaining(['meetings', 'metrics']));
  expect(intelligenceTopics('What is my progress?')).toEqual(['metrics']);
});

it('keeps definitions and general platform instructions on their existing route', () => {
  for (const text of ['What is a KSB?', 'Explain OTJH', 'How do I book MCM?', 'Where is Monthly Submission?']) expect(intelligenceTopics(text)).toEqual([]);
  for (const text of ['What are my hours?', 'Am I eligible for a weekly certificate?', 'Who is my coach?', 'What is my Monthly Submission status?', 'My outstanding actions']) expect(intelligenceTopics(text).length).toBeGreaterThan(0);
});

it.each(['commercial', 'apprenticeship'])('reuses canonical assignment grouping and saved statuses (%s)', async kind => {
  const source = { learner: { id: '42', name: 'Synthetic learner' }, components: [
    { componentId: 'A1', component: 'Assignment · Synthetic reflection', type: 'assignment', sessionDate: '2026-12-02', contentAvailable: true },
    { componentId: 'A2', component: 'Assignment · Revised work', type: 'assignment', sessionDate: '2026-12-03', contentAvailable: true },
    { componentId: 'OTHER', component: 'Assignment · Previous month', type: 'assignment', sessionDate: '2026-11-03', contentAvailable: true },
  ].map(row => ({ ...row, module: 'Synthetic module', week: 'Synthetic week', expectedOtjh: 1 })), componentMarkingStatus: {}, videoProgress: [], componentProgress: [] };
  const metadata = { covers: {}, activity_dates: {} };
  const saved = { statuses: { A1: 'submitted_for_tutor_review', A2: 'referred' }, submissionCounts: { A1: 1 } };
  vi.mocked(fetchMonthlySubmission).mockResolvedValue(source);
  vi.mocked(fetchMonthlySubmissionDates).mockResolvedValue(metadata);
  vi.mocked(readStatuses).mockResolvedValue(saved);
  const expected = groupMonthlyAssignments(source, metadata, null, saved.statuses, saved.submissionCounts).find(row => row.month === '2026-12')!;
  const signal = new AbortController().signal;
  const result = await monthlySubmissionAnswer({ kind, id: '42' }, 'My monthly submission in 2026-12', signal);
  for (const row of expected.assignments) {
    expect(result.text).toContain(`${row.title}: ${statusLabels[row.status]}`);
    expect(result.text).toContain(row.action);
  }
  const list = result.blocks[0];
  expect(list.kind).toBe('items');
  if (list.kind === 'items') expect(list.items.map(row => row.id)).toEqual(expected.assignments.map(row => row.id));
  expect(result.text).not.toContain('Previous month');
  expect(result.metrics.providerRequests).toBe(0);
  expect(result.metrics.httpReads).toBe(3);
  expect(readStatuses).toHaveBeenCalledWith(kind, '42', signal);
  expect(fetchMonthlySubmissionDates).toHaveBeenCalledWith(kind, '42', { signal, revalidate: true });
});

it('does not turn missing submissions or failed reads into completed work', async () => {
  vi.mocked(fetchMonthlySubmission).mockResolvedValue({ learner: { id: '42', name: '' }, components: [], componentMarkingStatus: {}, videoProgress: [], componentProgress: [] });
  vi.mocked(fetchMonthlySubmissionDates).mockResolvedValue({ covers: {}, activity_dates: {} });
  vi.mocked(readStatuses).mockResolvedValue({ statuses: {}, submissionCounts: {} });
  const result = await monthlySubmissionAnswer({ kind: 'commercial', id: '42' }, 'My monthly submission 2026-12', new AbortController().signal);
  expect(result.text).toContain('No scheduled monthly assignment');
  expect(result.text).toContain('does not mean all monthly requirements are complete');
  vi.mocked(readStatuses).mockRejectedValue(new Error('Unavailable'));
  await expect(monthlySubmissionAnswer({ kind: 'commercial', id: '42' }, 'My monthly submission 2026-12', new AbortController().signal)).rejects.toThrow('Unavailable');
});

it('rejects invalid months and arbitrary navigation while retaining learner-scoped routes', async () => {
  await expect(monthlySubmissionAnswer({ kind: 'commercial', id: '42' }, 'My monthly submission 2026-99', new AbortController().signal)).rejects.toThrow('valid month');
  for (const value of ['https://evil.invalid', '../admin', 'booking', 'issue-certificate']) expect(intelligenceDestination(value, { kind: 'commercial', id: '42' })).toBeNull();
  expect(intelligenceDestination('calendar', { kind: 'commercial', id: '42' })).toBe('/studio/calendar');
  expect(intelligenceDestination('monthly-logs', { kind: 'apprenticeship', id: '42' })).toBe('/learner/monthly-logs/apprenticeship/42');
});

it('presents the existing reminder decisions without marking anything read or completed', async () => {
  const markRead = vi.fn(), requestLoad = vi.fn(), refresh = vi.fn();
  const base: ReminderContext = { items: [], metrics: null, loading: true, errors: [], refresh, requestLoad, preview: false, basePath: '/studio', unread: 0, markRead };
  let state = base;
  const { result, rerender } = renderHook(() => useReminderAnswer(), { wrapper: ({ children }) => <StudioReminderContext.Provider value={state}>{children}</StudioReminderContext.Provider> });
  let pending: ReturnType<typeof result.current>;
  act(() => { pending = result.current(new AbortController().signal); });
  expect(requestLoad).toHaveBeenCalledOnce(); expect(refresh).toHaveBeenCalledOnce();
  state = { ...base, loading: false, items: [{ id: 'A1', category: 'deadlines', status: 'action-required', title: 'Synthetic action', statusLabel: 'Changes requested', detail: 'Review coach feedback.', date: null, href: '/ignored-model-url', actionLabel: 'Review' }] };
  act(() => rerender());
  const reply = await pending!;
  expect(reply.text).toContain('Synthetic action: Changes requested. Review coach feedback.');
  expect(reply.destinations).toEqual(['reminders']); expect(markRead).not.toHaveBeenCalled();
});

it('cancels reminder reads without emitting a stale answer', async () => {
  const state: ReminderContext = { items: [], metrics: null, loading: true, errors: [], refresh: vi.fn(), requestLoad: vi.fn(), preview: false, basePath: '/studio', unread: 0, markRead: vi.fn() };
  const { result } = renderHook(() => useReminderAnswer(), { wrapper: ({ children }) => <StudioReminderContext.Provider value={state}>{children}</StudioReminderContext.Provider> });
  const controller = new AbortController();
  const promise = result.current(controller.signal); controller.abort();
  await expect(promise).rejects.toThrow('Aborted');
});
