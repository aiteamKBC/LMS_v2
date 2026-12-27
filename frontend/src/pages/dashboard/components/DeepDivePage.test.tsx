import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchDeepDiveIlrContact, fetchDeepDiveRecord, fetchDeepDiveSummaries, updateDeepDiveRecord, type DeepDiveRecord } from '@/api/deepDive';
import { fetchEnrolmentBoard, fetchEnrolmentUsers } from '@/api/enrolmentUsers';
import type { UserListRow } from '@/pages/users/types';
import DeepDivePage, { BilRecordCheck } from './DeepDivePage';

vi.mock('@/api/deepDive', () => ({ fetchDeepDiveSummaries: vi.fn(), fetchDeepDiveRecord: vi.fn(), fetchDeepDiveIlrContact: vi.fn(), updateDeepDiveRecord: vi.fn() }));
vi.mock('@/api/enrolmentUsers', () => ({ fetchEnrolmentUsers: vi.fn(), fetchEnrolmentBoard: vi.fn() }));

function record(id: string, fullName: string, status: string, reviewedBy = '', createdAt = '2026-12-01T12:00:00Z') {
  return {
    id,
    identityKey: id,
    sourceFileName: 'test.xlsx',
    sourceFileHash: 'test',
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
    raw: { programmeStatus: status },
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

describe('Deep Dive learner statuses', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-01T12:00:00Z'));
    vi.mocked(updateDeepDiveRecord).mockReset();
    vi.mocked(fetchDeepDiveRecord).mockReset();
    vi.mocked(fetchDeepDiveIlrContact).mockResolvedValue({ uln: null, postcode: null });
    vi.mocked(fetchEnrolmentBoard).mockResolvedValue(null as never);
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

  afterEach(() => vi.useRealTimers());

  it('shows every status for the selected month and keeps earlier months available', async () => {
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
    await user.click(screen.getByRole('combobox', { name: 'Sync month' }));
    await user.click(screen.getByRole('option', { name: 'November 2026' }));
    expect(within(summary).getByText('Learners in scope').parentElement).toHaveTextContent('1');
    expect(within(table).getByText('Previous Learner')).toBeInTheDocument();
    expect(within(table).queryByText('Active Learner')).not.toBeInTheDocument();
  });

  it('uses the summary learner match instead of downloading the learner directory, and keeps it after opening the record', async () => {
    const user = userEvent.setup();
    const linked = { ...record('linked', 'Linked Learner', 'Active'),
      lmsLearner: { id: '42', name: 'Linked Learner', programmeStatus: 'Withdrawn', programme: 'Synthetic programme' } as UserListRow };
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: 1, records: [linked] });
    // The detail endpoint does not carry the match; the row must keep it.
    vi.mocked(fetchDeepDiveRecord).mockResolvedValue({ ...record('linked', 'Linked Learner', 'Active'), version: 2 });
    render(<DeepDivePage />);

    const table = await screen.findByRole('table', { name: 'Learner journey' });
    await waitFor(() => expect(within(table).getByText('Withdrawn')).toBeInTheDocument());
    expect(fetchEnrolmentUsers).not.toHaveBeenCalled();

    await user.click(within(table).getByText('Linked Learner'));
    await waitFor(() => expect(fetchDeepDiveRecord).toHaveBeenCalledWith('linked'));
    await waitFor(() => expect(fetchEnrolmentBoard).toHaveBeenCalledWith('42'));
    expect(within(table).getByText('Withdrawn')).toBeInTheDocument();
    expect(within(table).queryByText('Active')).not.toBeInTheDocument();
  });

  it('disables another sync once this month has 30 learners', async () => {
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: 30, records: Array.from({ length: 30 }, (_, index) =>
      record(String(index + 1), `Learner ${index + 1}`, 'Active'),
    ) });
    render(<DeepDivePage />);

    const button = await screen.findByRole('button', { name: '30 learners synced this month' });
    expect(button).toBeDisabled();
    expect(screen.getByText('30/30 synced in December 2026')).toBeInTheDocument();
    const summary = screen.getByRole('region', { name: 'Deep Dive summary' });
    expect(within(summary).getByText('Learners in scope').parentElement).toHaveTextContent('30');
  });

  it('shows the reconciled meeting dates and warns if LMS meetings are unavailable', async () => {
    const user = userEvent.setup();
    const source = { ...record('meeting', 'Meeting Learner', 'Active'), operational: {
      meetingsUnavailable: true,
      mcm: { last: '', next: '', lastCompleted: '', dates: [
        { number: 1, date: '2026-12-09', status: 'Scheduled' },
      ] },
    } } satisfies DeepDiveRecord;
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: 1, records: [source] });
    vi.mocked(fetchDeepDiveRecord).mockResolvedValue(source);
    render(<DeepDivePage />);

    const table = await screen.findByRole('table', { name: 'Learner journey' });
    await user.click(within(table).getByText('Meeting Learner'));
    expect(await screen.findByText('2026-12-09')).toBeInTheDocument();
    expect(screen.getByText('Scheduled')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('LMS meetings could not be loaded');
  });

  it('lets Quality edit the BIL decision and restore the Aptem value', async () => {
    const user = userEvent.setup();
    const source = { ...record('bil', 'BIL Learner', 'On break'), operational: {
      compliance: { bilRecord: true, bilSource: true, bilOverridden: false },
    } } satisfies DeepDiveRecord;
    const edited = { ...source, version: 2, operational: {
      compliance: { bilRecord: false, bilSource: true, bilOverridden: true },
    } } satisfies DeepDiveRecord;
    const restored = { ...source, version: 3 } satisfies DeepDiveRecord;
    vi.mocked(updateDeepDiveRecord).mockResolvedValueOnce(edited).mockResolvedValueOnce(restored);
    const onSaved = vi.fn();
    const { rerender } = render(<dl><BilRecordCheck record={source} onSaved={onSaved} /></dl>);

    expect(screen.getByText('Yes')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Edit BIL record' }));
    await user.selectOptions(screen.getByRole('combobox', { name: 'BIL record decision' }), 'no');
    await user.click(screen.getByRole('button', { name: 'Save BIL' }));
    await waitFor(() => expect(updateDeepDiveRecord).toHaveBeenCalledWith('bil', 1, { bilRecord: false }));
    rerender(<dl><BilRecordCheck record={edited} onSaved={onSaved} /></dl>);
    expect(screen.getByText('No')).toBeInTheDocument();
    expect(screen.getByText('Quality edit · Aptem: Yes')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Edit BIL record' }));
    await user.selectOptions(screen.getByRole('combobox', { name: 'BIL record decision' }), 'source');
    await user.click(screen.getByRole('button', { name: 'Save BIL' }));
    await waitFor(() => expect(updateDeepDiveRecord).toHaveBeenCalledWith('bil', 2, { bilRecord: null }));
    expect(onSaved).toHaveBeenCalledWith(restored);
  });

  it('keeps an unsaved notes draft when the BIL decision is saved', async () => {
    const user = userEvent.setup();
    const source = { ...record('bil', 'BIL Learner', 'On break'), notes: 'Original note', operational: {
      compliance: { bilRecord: true, bilSource: true, bilOverridden: false },
    } } satisfies DeepDiveRecord;
    const updated = { ...source, version: 2, operational: {
      compliance: { bilRecord: false, bilSource: true, bilOverridden: true },
    } } satisfies DeepDiveRecord;
    vi.mocked(fetchDeepDiveSummaries).mockResolvedValue({ count: 1, records: [source] });
    vi.mocked(fetchDeepDiveRecord).mockResolvedValue(source);
    vi.mocked(updateDeepDiveRecord).mockResolvedValue(updated);
    render(<DeepDivePage />);

    const table = await screen.findByRole('table', { name: 'Learner journey' });
    await user.click(within(table).getByText('BIL Learner'));
    await screen.findByText('Break in learning (BIL) record');
    await user.click(screen.getByRole('button', { name: 'Edit notes' }));
    const notes = screen.getByPlaceholderText('Write notes for this learner…');
    await user.type(notes, ' draft');
    await user.click(screen.getByRole('button', { name: 'Edit BIL record' }));
    await user.selectOptions(screen.getByRole('combobox', { name: 'BIL record decision' }), 'no');
    await user.click(screen.getByRole('button', { name: 'Save BIL' }));

    await waitFor(() => expect(screen.getByText('Quality edit · Aptem: Yes')).toBeInTheDocument());
    expect(notes).toHaveValue('Original note draft');
    expect(screen.getByRole('button', { name: 'Save notes' })).toBeInTheDocument();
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
