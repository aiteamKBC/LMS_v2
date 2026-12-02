import type { ReactNode } from 'react';
import { cleanup, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import LearnerModuleProgressPage from './page';
import { fetchCurriculumScopeLearnerKsbImpact } from '@/lib/curriculumApi';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock('@/components/feature/AppIcon', () => ({ AppIcon: () => <span /> }));
vi.mock('@/lib/curriculumApi', () => ({
  fetchCurriculumScopeLearnerKsbImpact: vi.fn(),
  fetchCurriculumScopeLearnerRoster: vi.fn(async () => ({ assignedLearners: [{ id: 1, enrolmentId: 11, name: 'Synthetic learner' }] })),
  fetchCurriculumJson: vi.fn(async () => ({ weekStructure: [] })),
  saveCurriculumActivityStatus: vi.fn(), fetchCurriculumActivityStatusHistory: vi.fn(),
}));

beforeEach(() => {
  vi.mocked(fetchCurriculumScopeLearnerKsbImpact).mockResolvedValue({
    learnerActivityPlan: [],
    otjhAchievement: { learners: [{ learnerId: 1, plannedOtjh: 20, achievedOtjh: 1 }] },
    moduleProgressOtjh: { learners: [{ learnerId: 1, plannedOtjh: 10, achievedOtjh: 4,
      historicalOtjh: 1, unallocatedAcceptedRecords: 0 }] },
  } as Awaited<ReturnType<typeof fetchCurriculumScopeLearnerKsbImpact>>);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('uses the shared module total and target, and explains that retained hours are included', async () => {
  render(<MemoryRouter initialEntries={['/?moduleId=M1&learnerId=1']}><LearnerModuleProgressPage /></MemoryRouter>);
  const metric = (await screen.findByRole('heading', { name: 'OTH Progress' })).closest('article')!;
  expect(within(metric).getByText('04:00:00 / 10:00:00')).toBeVisible();
  expect(within(metric).getByText('40%')).toBeVisible();
  expect(screen.getByText('Historical OTJH (included): 01:00:00')).toBeVisible();
  expect(screen.getByText(/Accepted hours from previous activities are included/)).toBeVisible();
  expect(fetchCurriculumScopeLearnerKsbImpact).toHaveBeenCalledTimes(1);
});
