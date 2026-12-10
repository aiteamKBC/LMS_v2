import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchDeepDiveSummaries, type DeepDiveRecord } from '@/api/deepDive';
import { fetchEnrolmentUsers } from '@/api/enrolmentUsers';
import type { UserListRow } from '@/pages/users/types';
import DeepDivePage from './DeepDivePage';

vi.mock('@/api/deepDive', () => ({ fetchDeepDiveSummaries: vi.fn() }));
vi.mock('@/api/enrolmentUsers', () => ({ fetchEnrolmentUsers: vi.fn() }));

function record(id: string, fullName: string, status: string, reviewedBy = '') {
  return {
    id,
    identityKey: id,
    sourceFileName: 'test.xlsx',
    sourceFileHash: 'test',
    sourceSheet: 'Learners',
    sourceRow: 1,
    fullName,
    lmsLearnerId: id === 'linked' ? '42' : null,
    firstName: fullName.split(' ')[0],
    surname: 'Learner',
    dateOfBirth: '',
    uln: '',
    qualification: '',
    level: '',
    startDate: '',
    practicalEndDate: '',
    apprenticeshipEndDate: '',
    plannedGatewayDate: '',
    plannedEpaDate: '',
    observer: '',
    raw: { programmeStatus: status },
    reviewedBy,
    notes: '',
    operational: {},
    version: 1,
    updatedBy: '',
    reviewedAt: null,
    createdAt: null,
    updatedAt: null,
  } satisfies DeepDiveRecord;
}

describe('Deep Dive learner scope', () => {
  beforeEach(() => {
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: 6, records: [
      record('active', 'Active Learner', ' Active ', 'Reviewer'),
      record('delivery', 'Delivery Learner', 'Delivery'),
      record('withdrawn', 'Withdrawn Learner', 'Withdrawn', 'Reviewer'),
      record('epa', 'EPA Learner', 'Entered EPA'),
      record('break', 'Break Learner', 'On break'),
      record('linked', 'Linked Learner', 'Active'),
    ] });
    vi.mocked(fetchEnrolmentUsers).mockResolvedValue([
      { id: '42', name: 'Linked Learner', programmeStatus: 'Withdrawn' } as UserListRow,
    ]);
  });

  it('shows only Active and Delivery learners in the table and review totals', async () => {
    const user = userEvent.setup();
    render(<DeepDivePage />);

    const table = await screen.findByRole('table', { name: 'Learner journey' });
    await waitFor(() => expect(within(table).getByText('Delivery Learner')).toBeInTheDocument());
    await waitFor(() => expect(within(table).queryByText('Linked Learner')).not.toBeInTheDocument());
    expect(within(table).getByText('Active Learner')).toBeInTheDocument();
    for (const name of ['Withdrawn Learner', 'EPA Learner', 'Break Learner', 'Linked Learner']) {
      expect(within(table).queryByText(name)).not.toBeInTheDocument();
    }

    const summary = screen.getByRole('region', { name: 'Deep Dive summary' });
    expect(within(summary).getByText('Learners in scope').parentElement).toHaveTextContent('2');
    expect(within(summary).getByRole('button', { name: /Learners reviewed/ })).toHaveTextContent('1');
    expect(within(summary).getByRole('button', { name: /Awaiting review/ })).toHaveTextContent('1');

    await user.click(within(summary).getByRole('button', { name: /Learners reviewed/ }));
    const dialog = screen.getByRole('dialog', { name: 'Learners reviewed' });
    expect(within(dialog).getByText('Active Learner')).toBeInTheDocument();
    expect(within(dialog).queryByText('Withdrawn Learner')).not.toBeInTheDocument();
  });
});
