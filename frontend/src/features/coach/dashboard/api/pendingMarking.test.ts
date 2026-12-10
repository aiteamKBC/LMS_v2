import { beforeEach, expect, it, vi } from 'vitest';
import { fetchPendingMarking } from './pendingMarking';
import { fetchMarkingQueue } from '@/features/coach/marking/api/markingApi';

vi.mock('@/features/coach/marking/api/markingApi', () => ({
  COACH_MARKING_KIND: 'assignment',
  fetchMarkingQueue: vi.fn(),
}));

const mockedQueue = vi.mocked(fetchMarkingQueue);

beforeEach(() => mockedQueue.mockReset());

it('uses the marking queue pending calculation and includes every page in the Dashboard popup', async () => {
  const submission = (id: string) => ({ id, learner: 'Example Learner', programme: '', activityType: 'assignment',
    activityTitle: id, module: '', week: '', status: 'pending', learningReflection: '',
    ksbCodes: [], applicationText: '', benefitExplanation: '', qualityScore: 100,
    coachFeedback: null, reviewedBy: null, submittedDisplay: '', elapsedDays: 0, isOverdue: false });
  mockedQueue.mockResolvedValueOnce({
    summary: { totalItems: 101, activeLearners: 2, pendingItems: 101, acceptedItems: 0,
      referredItems: 0, overdueItems: 2, assignmentItems: 101, reflectionItems: 0 },
    pagination: { page: 1, pageSize: 100, totalItems: 101, totalPages: 2,
      hasNext: true, hasPrevious: false },
    items: Array.from({ length: 100 }, (_, index) => submission(`assignment-${index + 1}`)),
  }).mockResolvedValueOnce({
    pagination: { page: 2, pageSize: 100, totalItems: 101, totalPages: 2,
      hasNext: false, hasPrevious: true },
    items: [submission('extra-activity-101')],
  });

  const result = await fetchPendingMarking();

  expect(result.count).toBe(101);
  expect(result.items).toHaveLength(101);
  expect(result.items[0].id).toBe('assignment-1');
  expect(result.items[100].id).toBe('extra-activity-101');
  expect(mockedQueue).toHaveBeenCalledTimes(2);
  expect(mockedQueue.mock.calls.map(([request]) => request)).toEqual([
    { scope: 'official', status: 'pending', kind: 'assignment', pageSize: 100, page: 1 },
    { scope: 'official', status: 'pending', kind: 'assignment', pageSize: 100, page: 2 },
  ]);
});

it('does not show a partial popup if the queue changes during pagination', async () => {
  mockedQueue.mockResolvedValue({
    summary: { totalItems: 3, activeLearners: 1, pendingItems: 3, acceptedItems: 0,
      referredItems: 0, overdueItems: 0, assignmentItems: 3, reflectionItems: 0 },
    pagination: { page: 1, pageSize: 100, totalItems: 3, totalPages: 1, hasNext: false, hasPrevious: false },
    items: [],
  });

  await expect(fetchPendingMarking()).rejects.toThrow('The marking queue changed while loading');
});
