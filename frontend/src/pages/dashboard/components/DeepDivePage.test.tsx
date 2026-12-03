import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchDeepDiveIlrContact, fetchDeepDiveRecord, fetchDeepDiveSummaries, type DeepDiveRecord } from '@/api/deepDive';
import { fetchEnrolmentUsers } from '@/api/enrolmentUsers';
import type { UserListRow } from '@/pages/users/types';
import DeepDivePage from './DeepDivePage';

vi.mock('@/api/deepDive', () => ({ fetchDeepDiveSummaries: vi.fn(), fetchDeepDiveRecord: vi.fn(), fetchDeepDiveIlrContact: vi.fn() }));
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

describe('Deep Dive journey navigation', () => {
  beforeEach(() => {
    const records = Array.from({ length: 12 }, (_, index) => ({
      ...record(`learner-${index + 1}`, `Learner ${String(index + 1).padStart(2, '0')}`, 'Active', index === 0 ? 'Reviewer' : ''),
      raw: { programmeStatus: 'Active', programme: index < 6 ? 'Business' : 'Marketing' },
    }));
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: records.length, records });
    vi.mocked(fetchEnrolmentUsers).mockResolvedValue([]);
    vi.mocked(fetchDeepDiveRecord).mockImplementation(async (id) => records.find((item) => item.id === id)!);
    vi.mocked(fetchDeepDiveIlrContact).mockResolvedValue({ uln: null, postcode: null });
  });

  it('paginates learners without reducing the summary counts and resets after a search', async () => {
    const user = userEvent.setup();
    render(<DeepDivePage />);
    const table = await screen.findByRole('table', { name: 'Learner journey' });
    expect(within(table).getByText('Learner 01')).toBeInTheDocument();
    expect(within(table).queryByText('Learner 06')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Previous page' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Next page' }));
    expect(within(table).getByText('Learner 06')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 6–10 of 12 learners');
    const summary = screen.getByRole('region', { name: 'Deep Dive summary' });
    expect(within(summary).getByText('Learners in scope').parentElement).toHaveTextContent('12');

    await user.type(screen.getByRole('textbox', { name: 'Search learner, email, reference or coach' }), 'Learner 02');
    expect(within(table).getByText('Learner 02')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 1–1 of 1 learners');
    expect(screen.getByRole('button', { name: 'Page 1' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled();
  });

  it('resets pagination when programme or review filters narrow the results', async () => {
    const user = userEvent.setup();
    render(<DeepDivePage />);
    await screen.findByRole('table', { name: 'Learner journey' });
    await user.click(screen.getByRole('button', { name: 'Page 3' }));
    await user.click(screen.getByRole('combobox', { name: 'Programme' }));
    await user.click(screen.getByRole('option', { name: 'Business' }));
    expect(screen.getByRole('status')).toHaveTextContent('Showing 1–5 of 6 learners');

    await user.click(screen.getByRole('button', { name: 'Next page' }));
    await user.click(screen.getByRole('combobox', { name: 'Review status' }));
    await user.click(screen.getByRole('option', { name: 'Reviewed' }));
    expect(screen.getByRole('status')).toHaveTextContent('Showing 1–1 of 1 learners');
    expect(within(screen.getByRole('table')).getByText('Learner 01')).toBeInTheDocument();
  });

  it('retains the current page between views and opens the existing learner detail dialog', async () => {
    const user = userEvent.setup();
    render(<DeepDivePage />);
    await screen.findByRole('table', { name: 'Learner journey' });
    await user.click(screen.getByRole('button', { name: 'Next page' }));
    await user.click(screen.getByRole('button', { name: 'Grid view' }));
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Grid view' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByText('Learner 06')).toBeInTheDocument();
    expect(screen.queryByText('Learner 01')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'View details for Learner 06' }));
    const dialog = await screen.findByRole('dialog', { name: 'Learner 06' });
    await waitFor(() => expect(fetchDeepDiveRecord).toHaveBeenCalledWith('learner-6'));
    await user.click(within(dialog).getByRole('button', { name: 'Close learner details' }));
    await user.click(screen.getByRole('button', { name: 'List view' }));
    expect(within(screen.getByRole('table')).getByText('Learner 06')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 6–10 of 12 learners');
  });

  it('shows an honest empty count and disabled pagination when filters match no learners', async () => {
    const user = userEvent.setup();
    render(<DeepDivePage />);
    await screen.findByRole('table', { name: 'Learner journey' });
    await user.type(screen.getByRole('textbox', { name: 'Search learner, email, reference or coach' }), 'No matching learner');
    expect(screen.getByText('No learners match the selected filters.')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 0–0 of 0 learners');
    expect(screen.getByRole('button', { name: 'Previous page' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled();
  });
});
