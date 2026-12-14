import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { LearnerDetail } from '@/api/learnerDetail';
import { fetchStudentActivity, subjectRequest } from '@/api/studentActivity';
import { useUnifiedLearningSummary } from './useSubjectLearningData';

vi.mock('@/api/studentActivity', () => ({
  fetchStudentActivity: vi.fn(), subjectRequest: vi.fn(), peekStudentActivity: () => undefined,
}));
vi.mock('@/api/learnerRead', () => ({ peekLearnerJson: () => undefined }));
afterEach(() => vi.clearAllMocks());

const learner = { studentActivityAvailable: false, modules: [], components: [] } as unknown as LearnerDetail;
it.each(['commercial', 'apprenticeship'] as const)('loads canonical hours without imported history for %s', async kind => {
  const payload = { activities: [], subjects: [], canonical_otjh_activities: [
    { id: 'weekly:1', kind: 'weekly_page_reading', componentTitle: 'Reading of Projects, Control & Value', actualSeconds: 90 },
  ], recorded_otjh_total: 90 / 3600 };
  vi.mocked(fetchStudentActivity).mockResolvedValue(payload as Awaited<ReturnType<typeof fetchStudentActivity>>);
  vi.mocked(subjectRequest).mockResolvedValue({});
  const { result } = renderHook(() => useUnifiedLearningSummary(learner, kind, '201', true, true));
  await waitFor(() => expect(result.current.data).toEqual(payload));
  expect(fetchStudentActivity).toHaveBeenCalledWith(kind, '201', expect.any(AbortSignal));
});

it('preserves the availability gate for existing non-hours consumers', async () => {
  vi.mocked(subjectRequest).mockResolvedValue({});
  const { result } = renderHook(() => useUnifiedLearningSummary(learner, 'commercial', '201'));
  await waitFor(() => expect(subjectRequest).toHaveBeenCalled());
  expect(fetchStudentActivity).not.toHaveBeenCalled();
  expect(result.current.data).toBeNull();
});
