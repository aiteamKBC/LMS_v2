import type { ReactNode } from 'react';
import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import TutorLearnersPage from '../page';

const identity = vi.hoisted(() => ({ isInitialized: true, canChooseTutor: false, isViewingAsTutor: false, email: 't@example.test', name: 'Tutor' }));
vi.mock('@/hooks/useTutorIdentity', () => ({ useTutorIdentity: () => identity }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock('@/api/tutorWorkspace', () => ({
  fetchTutorWorkspace: vi.fn().mockResolvedValue({
    linked: true,
    assignedModuleIds: ['M1', 'M2'],
    modules: [{ moduleCatalogueId: 'M1', title: 'First module' }, { moduleCatalogueId: 'M2', title: 'Second module' }],
  }),
}));

const learner = (id: number, name: string, modules: { id: string; name: string; progress: number | null }[], progress: number | null) => ({
  id, name, email: '', programme: '', cohort: '', group: '', modules, progress, attendance: 0, evidenceSubmitted: 0,
  evidenceRequired: 0, lastActive: '', riskLevel: 'low', ksbStatus: 'Not available', ksbCompleted: 0, ksbTarget: 0, otjhHours: 0, otjhTarget: 0,
});
vi.mock('@/api/tutorLearners', () => ({ fetchTutorLearners: vi.fn() }));

it('shows each module its own progress and leaves empty plans out of the average', async () => {
  const { fetchTutorLearners } = await import('@/api/tutorLearners');
  vi.mocked(fetchTutorLearners).mockResolvedValue([
    learner(1, 'Learner A', [{ id: 'M1', name: '', progress: 40 }], 40),
    learner(2, 'Learner B', [{ id: 'M1', name: '', progress: null }, { id: 'M2', name: '', progress: null }], null),
  ] as never);
  render(<TutorLearnersPage />);

  const first = (await screen.findByText('First module')).closest('article')!;
  expect(first.textContent).toContain('40%Avg progress');
  expect(first.textContent).toContain('Progress40%');
  expect(first.textContent).toContain('ProgressNo activities in plan');
  const second = screen.getByText('Second module').closest('article')!;
  expect(second.textContent).toContain('N/AAvg progress');
});
