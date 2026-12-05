import type { ReactNode } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import AttendancePage from './page';
import userEvent from '@testing-library/user-event';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <>{children}</> }));
vi.mock('@/hooks/useBulkAttendanceData', () => {
  const data = {
    programmes: [{ id: 'P1', name: 'Example programme', code: 'P1' }, { id: 'P2', name: 'Other programme', code: 'P2' }],
    cohorts: [
      { id: 'C1', name: 'Current intake', programmeId: 'P1', startDate: '' },
      { id: 'C2', name: 'Previous intake', programmeId: 'P1', startDate: '', historical: true },
      { id: 'C3', name: 'Other intake', programmeId: 'P2', startDate: '' },
    ],
    groups: [], modules: [], learners: [{ id: 'kbc:101', kbcId: '101', name: 'Example Learner',
      email: 'learner@example.invalid', programmeId: 'P1', cohortId: '', cohort: 'Current intake',
      groupId: '', endDate: '', status: 'Active' }],
    lectures: [], loading: false, error: null, retry: vi.fn(),
  };
  return { useBulkAttendanceData: () => data };
});
vi.mock('@/api/bulkAttendanceLearners', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/api/bulkAttendanceLearners')>(),
  fetchBulkAttendanceKbcRecent: vi.fn().mockResolvedValue({ recent: {}, warnings: [] }),
}));
vi.mock('@/lib/curriculumApi', () => ({
  fetchCurriculumScopeLearnerRoster: vi.fn().mockResolvedValue({ assignedLearners: [] }),
}));

describe('Bulk cohort selector', () => {
  it('shows the learner cohort in the table before choosing any filter', async () => {
    render(<AttendancePage />);
    await screen.findByText('Example Learner');
    expect(screen.getAllByText('Current intake')[0]).toBeVisible();
  });

  it('shows historical and name-filtered cohorts while preserving programme scoping', async () => {
    const user = userEvent.setup();
    render(<AttendancePage />);
    await user.click(screen.getByRole('button', { name: /Cohort\s*All Cohorts/i }));
    expect(screen.getByRole('button', { name: 'Previous intake (Archived)' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Other intake' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: /Programme\s*All Programmes/i }));
    await user.click(screen.getByRole('button', { name: 'Example programme' }));
    await user.click(screen.getByRole('button', { name: /Cohort\s*All Cohorts/i }));
    expect(screen.getByRole('button', { name: 'Previous intake (Archived)' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Other intake' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Previous intake (Archived)' }));
    await waitFor(() => expect(screen.getByRole('button', { name: /Cohort\s*Previous intake \(Archived\)/i })).toBeVisible());
  });
});
