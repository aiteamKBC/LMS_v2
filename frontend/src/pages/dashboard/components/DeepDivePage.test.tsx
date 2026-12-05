import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchDeepDiveIlrContact, fetchDeepDiveRecord, fetchDeepDiveSummaries, type DeepDiveRecord } from '@/api/deepDive';
import { fetchEnrolmentBoard, fetchEnrolmentUsers } from '@/api/enrolmentUsers';
import type { UserListRow } from '@/pages/users/types';
import DeepDivePage from './DeepDivePage';

vi.mock('@/api/deepDive', () => ({ fetchDeepDiveSummaries: vi.fn(), fetchDeepDiveRecord: vi.fn(), fetchDeepDiveIlrContact: vi.fn() }));
vi.mock('@/api/enrolmentUsers', () => ({ fetchEnrolmentUsers: vi.fn(), fetchEnrolmentBoard: vi.fn() }));

function record(id: string, fullName: string, status: string, reviewedBy = '', createdAt = '2026-12-01T12:00:00Z') {
  return {
    id,
    identityKey: `lms:${id}`,
    sourceFileName: 'LMS Created_users monthly sync',
    sourceFileHash: '',
    sourceSheet: 'Created_users',
    sourceRow: 1,
    fullName,
    lmsLearnerId: id === 'linked' ? '42' : id,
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
    raw: { source: 'enrolment.Created_users', programmeStatus: status },
    reviewedBy,
    notes: '',
    operational: {},
    version: 1,
    updatedBy: '',
    reviewedAt: null,
    createdAt,
    updatedAt: null,
  } satisfies DeepDiveRecord;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-03T12:00:00Z'));
  vi.mocked(fetchEnrolmentBoard).mockResolvedValue(null as never);
});

afterEach(() => vi.useRealTimers());

describe('Deep Dive learner scope', () => {
  beforeEach(() => {
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: 7, records: [
      record('active', 'Active Learner', ' Active ', 'Reviewer'),
      record('delivery', 'Delivery Learner', 'Delivery'),
      record('withdrawn', 'Withdrawn Learner', 'Withdrawn', 'Reviewer'),
      record('epa', 'EPA Learner', 'Entered EPA'),
      record('break', 'Break Learner', 'On break'),
      record('linked', 'Linked Learner', 'Active'),
      record('old', 'Previous Learner', 'Completed', '', '2026-11-15T12:00:00Z'),
    ] });
    vi.mocked(fetchEnrolmentUsers).mockResolvedValue([
      { id: '42', name: 'Linked Learner', programmeStatus: 'Withdrawn' } as UserListRow,
    ]);
  });

  it('shows this month’s learners and keeps the previous month available', async () => {
    const user = userEvent.setup();
    render(<DeepDivePage />);

    const table = await screen.findByRole('table', { name: 'Learner journey' });
    await waitFor(() => expect(within(table).getByText('Delivery Learner')).toBeInTheDocument());
    expect(within(table).getByText('Active Learner')).toBeInTheDocument();
    for (const name of ['EPA Learner', 'Break Learner', 'Linked Learner']) {
      expect(within(table).getByText(name)).toBeInTheDocument();
    }
    await user.click(screen.getByRole('button', { name: 'Next page' }));
    expect(within(table).getByText('Withdrawn Learner')).toBeInTheDocument();
    expect(within(table).queryByText('Previous Learner')).not.toBeInTheDocument();

    const summary = screen.getByRole('region', { name: 'Deep Dive summary' });
    expect(within(summary).getByText('Learners in scope').parentElement).toHaveTextContent('6');
    expect(within(summary).getByRole('button', { name: /Learners reviewed/ })).toHaveTextContent('2');
    expect(within(summary).getByRole('button', { name: /Awaiting review/ })).toHaveTextContent('4');

    await user.click(within(summary).getByRole('button', { name: /Learners reviewed/ }));
    const dialog = screen.getByRole('dialog', { name: 'Learners reviewed' });
    expect(within(dialog).getByText('Active Learner')).toBeInTheDocument();
    expect(within(dialog).getByText('Withdrawn Learner')).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Close review status list' }));
    await user.click(screen.getByRole('combobox', { name: 'Review month' }));
    await user.click(screen.getByRole('option', { name: 'November 2026' }));
    expect(within(summary).getByText('Learners in scope').parentElement).toHaveTextContent('1');
    expect(within(table).getByText('Previous Learner')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 1–1 of 1 learners');
  });

  it('counts 30 current sync learners separately from 13 older and workbook records', async () => {
    const user = userEvent.setup();
    const current = Array.from({ length: 30 }, (_, index) => record(`current-${index}`, `Current Learner ${index}`, 'Active', index === 0 ? 'Reviewer' : ''));
    const previous = Array.from({ length: 13 }, (_, index) => record(`previous-${index}`, `Previous Learner ${index}`, 'Delivery', '', '2026-11-15T12:00:00Z'));
    previous[0] = { ...previous[0], lmsLearnerId: current[1].lmsLearnerId, identityKey: `lms:2026-11:${current[1].lmsLearnerId}` };
    const workbook = { ...record('imported', 'Workbook Learner', 'Active'), identityKey: 'workbook:imported', sourceFileName: 'test.xlsx', raw: { programmeStatus: 'Active' } };
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: 44, records: [...current, ...previous, workbook] });
    vi.mocked(fetchEnrolmentUsers).mockResolvedValue([]);
    render(<DeepDivePage />);

    const summary = await screen.findByRole('region', { name: 'Deep Dive summary' });
    await waitFor(() => expect(within(summary).getByText('Learners in scope').parentElement).toHaveTextContent('30'));
    expect(within(summary).getByRole('button', { name: /Learners reviewed/ })).toHaveTextContent('1');
    expect(within(summary).getByRole('button', { name: /Awaiting review/ })).toHaveTextContent('29');
    expect(screen.getByRole('button', { name: '30 learners synced this month' })).toBeDisabled();
    expect(screen.getByText('30/30 synced in December 2026')).toBeInTheDocument();

    await user.click(screen.getByRole('combobox', { name: 'Review month' }));
    await user.click(screen.getByRole('option', { name: 'November 2026' }));
    expect(within(summary).getByText('Learners in scope').parentElement).toHaveTextContent('13');
    expect(screen.getByText('Previous Learner 0')).toBeInTheDocument();

    await user.click(screen.getByRole('combobox', { name: 'Review month' }));
    await user.click(screen.getByRole('option', { name: 'December 2026' }));
    await user.click(screen.getByRole('combobox', { name: 'Record source' }));
    await user.click(screen.getByRole('option', { name: 'Workbook imports' }));
    expect(within(summary).getByText('Learners in scope').parentElement).toHaveTextContent('1');
    expect(screen.getByText('Workbook Learner')).toBeInTheDocument();
  });

  it('archives reviewed learners from completed months with search and opens their original record', async () => {
    const user = userEvent.setup();
    const november = record('november-reviewed', 'November Reviewed', 'Completed', 'Reviewer', '2026-11-15T12:00:00Z');
    const october = record('october-reviewed', 'October Reviewed', 'Completed', 'Reviewer', '2026-10-15T12:00:00Z');
    const novemberPending = record('november-pending', 'November Pending', 'Delivery', '', '2026-11-15T12:00:00Z');
    const december = record('december-reviewed', 'December Reviewed', 'Active', 'Reviewer');
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: 4, records: [november, october, novemberPending, december] });
    vi.mocked(fetchDeepDiveRecord).mockImplementation(async (id) => [november, october, novemberPending, december].find((item) => item.id === id)!);
    vi.mocked(fetchDeepDiveIlrContact).mockResolvedValue({ uln: null, postcode: null });
    vi.mocked(fetchEnrolmentUsers).mockResolvedValue([]);
    render(<DeepDivePage />);

    const summary = await screen.findByRole('region', { name: 'Deep Dive summary' });
    await waitFor(() => expect(within(summary).getByRole('button', { name: /Draft/ })).toHaveTextContent('2'));
    expect(within(summary).getByRole('button', { name: /Learners reviewed/ })).toHaveTextContent('1');
    await user.click(within(summary).getByRole('button', { name: /Draft/ }));
    const dialog = screen.getByRole('dialog', { name: 'Draft' });
    expect(within(dialog).getByText('November Reviewed')).toBeInTheDocument();
    expect(within(dialog).getByText('October Reviewed')).toBeInTheDocument();
    expect(within(dialog).getByText('November 2026')).toBeInTheDocument();
    expect(within(dialog).queryByText('November Pending')).not.toBeInTheDocument();
    expect(within(dialog).queryByText('December Reviewed')).not.toBeInTheDocument();

    await user.type(within(dialog).getByRole('searchbox', { name: 'Search draft learners' }), 'October');
    expect(within(dialog).getByText('October Reviewed')).toBeInTheDocument();
    expect(within(dialog).queryByText('November Reviewed')).not.toBeInTheDocument();
    expect(within(dialog).getByText('1 learner of 2')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: /October Reviewed/ }));

    const detail = await screen.findByRole('dialog', { name: /October Reviewed/ });
    expect(within(detail).getByRole('button', { name: 'Reviewed' })).toBeDisabled();
    expect(screen.getByRole('combobox', { name: 'Review month' })).toHaveTextContent('October 2026');
    expect(fetchDeepDiveRecord).toHaveBeenCalledWith('october-reviewed');
  });

  it('moves a reviewed month into Draft when the business month ends', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
    vi.setSystemTime(new Date('2026-12-31T23:59:00Z'));
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: 1, records: [record('year-end', 'Year End Reviewed', 'Active', 'Reviewer')] });
    vi.mocked(fetchEnrolmentUsers).mockResolvedValue([]);
    render(<DeepDivePage />);

    const summary = await screen.findByRole('region', { name: 'Deep Dive summary' });
    await waitFor(() => expect(within(summary).getByRole('button', { name: /Learners reviewed/ })).toHaveTextContent('1'));
    expect(within(summary).getByRole('button', { name: /Draft/ })).toHaveTextContent('0');

    act(() => {
      vi.setSystemTime(new Date('2027-01-01T00:01:00Z'));
      vi.advanceTimersByTime(60_000);
    });
    expect(within(summary).getByRole('button', { name: /Draft/ })).toHaveTextContent('1');
  });
});

describe('Deep Dive journey navigation', () => {
  beforeEach(() => {
    const records = Array.from({ length: 12 }, (_, index) => ({
      ...record(`learner-${index + 1}`, `Learner ${String(index + 1).padStart(2, '0')}`, 'Active', index === 0 ? 'Reviewer' : ''),
      raw: { source: 'enrolment.Created_users', programmeStatus: 'Active', programme: index < 6 ? 'Business' : 'Marketing' },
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
