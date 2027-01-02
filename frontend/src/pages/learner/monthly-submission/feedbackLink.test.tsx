import type { ReactNode } from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import MonthlySubmissionPage from './page';

const updated = '2026-12-31T09:20:00Z';
const extra = { activityId: 'extra:one', title: 'Workplace visit', status: 'rejected', submittedAt: '2026-08-10T10:00:00Z', month: '2026-08',
  answer: 'Answer', reflection: '', ksbs: [], hours: '1', coachFeedback: 'Extra feedback', reviewedBy: 'Coach', reviewedAt: updated, feedbackUpdatedAt: updated };
const component = (id: string, date: string) => ({ id, title: id, status: 'todo', submitted: false, date });

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock('@/hooks/useMyLearner', () => ({ useResolvedLearner: (kind: string, id: string) => ({ kind, id }) }));
vi.mock('./useMonthlySubmission', () => ({ useMonthlySubmission: () => ({ real: { trainingPlan: [] }, loading: false, loadError: null, refresh: vi.fn(), includesDetails: false }) }));
vi.mock('./useHistoricalAssignments', () => ({ useHistoricalAssignments: () => ({ rows: [], loading: false, error: null, retry: vi.fn() }) }));
vi.mock('@/api/extraActivities', () => ({ useExtraActivities: () => ({ activities: [extra], loading: false, error: '', refresh: vi.fn() }) }));
vi.mock('./useMonthlyAssignmentPlan', () => ({ useMonthlyAssignmentPlan: () => ({ errors: [], loading: false, statuses: {}, counts: {}, refresh: vi.fn() }) }));
vi.mock('./AssignmentDetailsCard', () => ({ AssignmentDetailsCard: ({ assignment }: { assignment: { id: string } }) => <p>Selected {assignment.id}</p> }));
vi.mock('./model', async original => ({
  ...await original<typeof import('./model')>(),
  groupMonthlyAssignments: () => ['2026-08', '2026-09', '2026-10'].map((month, index) => ({ month, label: month, topics: [], planAssignments: [], submitted: 0, assignments: [component(`A${index + 1}`, `${month}-15`)] })),
}));

beforeEach(() => sessionStorage.setItem('monthly-assignment-selection:commercial:125', JSON.stringify({ month: '2026-10' })));
afterEach(() => { cleanup(); sessionStorage.clear(); });

const mount = (query: string) => render(<MemoryRouter initialEntries={[`/learner/monthly-submission/commercial/125${query}`]}>
  <Routes><Route path="/learner/monthly-submission/:kind/:id" element={<MonthlySubmissionPage />} /></Routes></MemoryRouter>);

it('opens the month holding the work a feedback notification names, over a remembered month', async () => {
  mount('?view=extras&assignment=extra%3Aone');
  expect(await screen.findByText('Extra feedback')).toBeVisible();
  expect(screen.getByText(/Feedback updated/)).toHaveTextContent('31 Dec 2026, 09:20 (UK time)');
  cleanup();
  mount('?assignment=A2');
  expect(await screen.findByRole('combobox', { name: 'Choose month' })).toHaveValue('2026-09');
});
