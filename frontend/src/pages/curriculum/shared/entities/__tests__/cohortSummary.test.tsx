import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { CohortFormDrawer } from '../forms';

vi.mock('@/lib/curriculumApi', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/curriculumApi')>(),
  fetchCurriculumRecordSnapshot: vi.fn(async () => ({ revision: 'test', record: null })),
  previewCohortEndDate: vi.fn(async () => ({
    baseEndDate: '2027-12-12', practicalEndDate: '2027-12-12', warnings: ['Preview warning'],
  })),
}));

afterEach(cleanup);

it('keeps both contract dates and preview warnings with a single separate week summary', async () => {
  render(<MemoryRouter><CohortFormDrawer open programmes={[]} onClose={vi.fn()} onSaved={vi.fn()}
    cohort={{ id: 'example', name: 'Example cohort', programmeId: 'p', programme: 'Programme',
      startDate: '2026-12-13', endDate: '2027-12-12', durationMonths: 12, status: 'planned',
      learners: 0, groups: [], modules: [], sessions: 0, color: '#6d28d9', progress: 0, attendance: 0 }}
    holidays={[{ id: 'test', label: 'Example holiday', startDate: '2026-12-25', endDate: '2026-12-25', source: 'gov.uk' }]}
  /></MemoryRouter>);
  expect(await screen.findByText('Preview warning')).toBeInTheDocument();
  expect(screen.getByText('Practical:').parentElement).toHaveTextContent('12 Dec 2027');
  expect(screen.getByText('Apprenticeship:')).toBeInTheDocument();
  expect(screen.getByText('Weeks in this cohort')).toBeInTheDocument();
  expect(screen.getByText('53 weeks')).toBeInTheDocument();
  expect(screen.getByText(/1 holiday day/)).toBeInTheDocument();
  expect(screen.queryByText('Weeks:')).not.toBeInTheDocument();
  expect(screen.queryByText(/53 min/)).not.toBeInTheDocument();
});
