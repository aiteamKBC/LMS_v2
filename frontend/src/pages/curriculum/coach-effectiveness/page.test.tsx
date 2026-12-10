import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { PropsWithChildren } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { allQualityReviewTickets, coachEffectivenessReviews, type CoachEffectivenessReview, type QualityReviewTicket, type QualityReviewTicketListItem } from '@/api/coachingQualityReviews';
import { curriculumNavItems } from '@/mocks/navigation';
import routes from '@/router/config';
import CoachEffectivenessPage from './page';
import { downloadCoachEffectivenessReportPdf } from './reportPdf';

vi.mock('@/components/feature/WorkspaceShell', () => ({
  WorkspaceShell: ({ children }: PropsWithChildren) => <div>{children}</div>,
}));
vi.mock('@/api/coachingQualityReviews', async () => {
  const actual = await vi.importActual<typeof import('@/api/coachingQualityReviews')>('@/api/coachingQualityReviews');
  return { ...actual, coachEffectivenessReviews: vi.fn(), allQualityReviewTickets: vi.fn(), invalidateQualityReviews: vi.fn() };
});
vi.mock('./reportPdf', () => ({ downloadCoachEffectivenessReportPdf: vi.fn() }));

const ticket = (id: string): QualityReviewTicket => ({ id, publicId: id, status: 'Open', assignedTo: '',
  assignedAccountId: null, notesCount: 0, notes: [], lastUpdate: '', version: 'v', syncPending: false });
const ticketed = (...entries: Array<[string, string]>): QualityReviewTicketListItem[] => entries.map(([reviewId, publicId]) => ({
  reviewId, formTitle: 'MCM', coachName: 'Coach One', learnerName: 'Synthetic Learner', meetingStartsAt: null,
  requestedAt: '2026-01-01T10:00:00Z', ticket: ticket(publicId) }));

beforeEach(() => { vi.mocked(allQualityReviewTickets).mockResolvedValue([]); vi.mocked(downloadCoachEffectivenessReportPdf).mockClear(); });

describe('Coach Effectiveness page', () => {
  it('has a protected Recording Quality destination and renders the page', () => {
    vi.mocked(coachEffectivenessReviews).mockResolvedValue([]);
    const recordingQuality = curriculumNavItems.find((item) => item.id === 'curriculum-coaching-recordings');
    const destination = recordingQuality?.children?.find((item) => item.label === 'Coach Quality');
    expect(destination?.permissionParentId).toBe('curriculum-quality-assurance');
    expect(recordingQuality?.children?.findIndex((item) => item.id === destination?.id)).toBeLessThan(
      recordingQuality?.children?.findIndex((item) => item.id === 'curriculum-quality-deep-dive') ?? -1,
    );
    expect(routes.find((route) => route.children)?.children?.some((route) => route.path === destination?.href)).toBe(true);

    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
    expect(screen.getByRole('heading', { name: 'Coach Quality' })).toBeInTheDocument();
  });

  it('filters coach charts and summary using completed quality reviews', async () => {
    const user = userEvent.setup();
    const records: CoachEffectivenessReview[] = [
      { id:'one-1',coachEmail:'one@example.invalid',coachName:'Coach One',startsAt:'2026-01-01T10:00:00Z',meetingKey:'one-m1',formKey:'MCM',formTitle:'MCM',criteria:[{id:'planning',label:'Planning',rating:'red'}] },
      { id:'one-2',coachEmail:'one@example.invalid',coachName:'Coach One',startsAt:'2026-02-01T10:00:00Z',meetingKey:'one-m2',formKey:'MCM',formTitle:'MCM',criteria:[{id:'planning',label:'Planning',rating:'amber'}] },
      { id:'two-1',coachEmail:'two@example.invalid',coachName:'Coach Two',startsAt:'2026-02-02T10:00:00Z',meetingKey:'two-m1',formKey:'MCM',formTitle:'MCM',criteria:[{id:'planning',label:'Planning',rating:'green'}] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
    const summary = await screen.findByRole('region', { name: 'Coach effectiveness summary' });
    expect(within(summary).getByText('Meetings reviewed').parentElement).toHaveTextContent('3');
    expect(within(summary).getByText('Recurring issues').parentElement).toHaveTextContent('1');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Coach' }), 'two@example.invalid');
    await waitFor(() => expect(within(summary).getByText('Meetings reviewed').parentElement).toHaveTextContent('1'));
    expect(within(summary).getByText('Red ratings').parentElement).toHaveTextContent('0');
    expect(within(summary).getByText('Recurring issues').parentElement).toHaveTextContent('0');
  });

  it('shows combined analysis and monthly chart for All coaches, then scopes both to one coach', async () => {
    const user = userEvent.setup();
    const records: CoachEffectivenessReview[] = [
      { id: 'one-1', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-01-01T10:00:00Z', meetingKey: 'one-m1', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
      { id: 'two-1', coachEmail: 'two@example.invalid', coachName: 'Coach Two', startsAt: '2026-01-02T10:00:00Z', meetingKey: 'two-m1', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'amber' }] },
      { id: 'one-2', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-02-01T10:00:00Z', meetingKey: 'one-m2', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'amber' }] },
      { id: 'two-2', coachEmail: 'two@example.invalid', coachName: 'Coach Two', startsAt: '2026-02-02T10:00:00Z', meetingKey: 'two-m2', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
    const trend = await screen.findByRole('region', { name: 'Coach improvement trend chart' });
    expect(screen.getByRole('heading', { name: 'Improvement and decline' })).toBeInTheDocument();
    const trendData = within(trend).getByRole('table', { name: 'Monthly improvement and decline data' });
    expect(within(trendData).getByRole('row', { name: 'Feb 2026 2 1 (50%) 1 (50%) 0 (0.0%)' })).toBeInTheDocument();
    expect(within(trend).queryByText(/Each pie represents/)).not.toBeInTheDocument();
    expect(within(trend).queryByText(/Latest month/)).not.toBeInTheDocument();
    expect(screen.getByText(/Each bar combines assessed criteria from all selected coach meetings in that month/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'View Coach Two coach analysis' }));
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Coach' })).toHaveValue('two@example.invalid'));
    expect(screen.getByRole('combobox', { name: 'Coach' })).toHaveValue('two@example.invalid');
    expect(within(trendData).getByRole('row', { name: 'Feb 2026 1 0 (0%) 1 (100%) 0 (0.0%)' })).toBeInTheDocument();
  });

  it('combines separate meetings on the same day into one monthly count bar', async () => {
    const user = userEvent.setup();
    const records: CoachEffectivenessReview[] = [
      { id: 'jan-one', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-01-12T09:00:00Z', meetingKey: 'm1', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
      { id: 'jan-two', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-01-12T11:00:00Z', meetingKey: 'm2', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'amber' }] },
      { id: 'feb', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-02-12T09:00:00Z', meetingKey: 'm3', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'green' }] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);

    const counts = await screen.findByRole('table', { name: 'Monthly Red Amber and Green counts' });
    expect(within(counts).getAllByRole('row')).toHaveLength(3);
    expect(within(counts).getByRole('row', { name: 'Jan 2026 1 1 0' })).toBeInTheDocument();
    expect(within(counts).getByRole('row', { name: 'Feb 2026 0 0 1' })).toBeInTheDocument();

    await user.selectOptions(screen.getByRole('combobox', { name: 'Month' }), '2026-01');
    await waitFor(() => expect(within(counts).getAllByRole('row')).toHaveLength(2));
    expect(within(counts).getByRole('row', { name: 'Jan 2026 1 1 0' })).toBeInTheDocument();
  });

  it('filters the dashboard and PDF by inclusive dates and sorts coach rows', async () => {
    const user = userEvent.setup();
    const records: CoachEffectivenessReview[] = [
      { id: 'before', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-03-31T20:00:00Z', meetingKey: 'one-m1', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
      { id: 'in-one', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-03-31T23:30:00Z', meetingKey: 'one-m2', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'amber' }] },
      { id: 'in-two', coachEmail: 'two@example.invalid', coachName: 'Coach Two', startsAt: '2026-04-01T10:00:00Z', meetingKey: 'two-m1', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
      { id: 'after', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-04-02T10:00:00Z', meetingKey: 'one-m3', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'gold' }] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
    await screen.findByRole('table', { name: 'Coaches to support' });
    fireEvent.change(screen.getByLabelText('From date'), { target: { value: '2026-04-01' } });
    fireEvent.change(screen.getByLabelText('To date'), { target: { value: '2026-04-01' } });
    const summary = screen.getByRole('region', { name: 'Coach effectiveness summary' });
    await waitFor(() => expect(within(summary).getByText('Meetings reviewed').parentElement).toHaveTextContent('2'));
    expect(within(summary).getByText('Red ratings').parentElement).toHaveTextContent('1');
    expect(within(summary).getByText('Amber ratings').parentElement).toHaveTextContent('1');
    expect(within(screen.getByRole('table', { name: 'Monthly improvement and decline data' })).getByRole('row', { name: 'Apr 2026 1 1 (100%) 0 (0%) 0 (0.0%)' })).toBeInTheDocument();
    const table = screen.getByRole('table', { name: 'Coaches to support' });
    expect(within(table).getAllByRole('row')).toHaveLength(3);
    expect(within(table).getAllByRole('row')[1]).toHaveTextContent('Coach Two');
    await user.click(within(table).getByRole('button', { name: /^Coach/ }));
    expect(within(table).getAllByRole('row')[1]).toHaveTextContent('Coach One');
    await user.click(screen.getByRole('button', { name: 'Export report' }));
    await waitFor(() => expect(downloadCoachEffectivenessReportPdf).toHaveBeenCalledWith(
      expect.arrayContaining([expect.objectContaining({ report: expect.objectContaining({ meetings: 2 }) })]),
      expect.objectContaining({ month: 'All months; dates 2026-04-01 to 2026-04-01' }),
    ));
    fireEvent.change(screen.getByLabelText('To date'), { target: { value: '2026-03-30' } });
    expect(screen.getByRole('alert')).toHaveTextContent('From date must be on or before To date.');
    expect(screen.getByRole('button', { name: 'Export report' })).toBeDisabled();
  });

  it('shows an empty rating state instead of a 100% bar when a reviewed meeting has no assessed criteria', async () => {
    vi.mocked(coachEffectivenessReviews).mockResolvedValue([
      { id: 'unrated', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-04-01T10:00:00Z',
        meetingKey: 'one-m1', formKey: 'MCM', formTitle: 'MCM', criteria: [] },
    ]);
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
    const summary = await screen.findByRole('region', { name: 'Coach effectiveness summary' });
    expect(within(summary).getByText('Meetings reviewed').parentElement).toHaveTextContent('1');
    expect(screen.getByText('No assessed criteria in this period.')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Ratings by month chart' })).not.toBeInTheDocument();
    expect(screen.getByText('No eligible next rated meeting in this period.')).toBeInTheDocument();
  });

  it('shows a load error and recovers when the user refreshes', async () => {
    const user = userEvent.setup();
    vi.mocked(coachEffectivenessReviews).mockRejectedValueOnce(new Error('Quality data unavailable'))
      .mockResolvedValueOnce([{ id: 'recovered', coachEmail: 'one@example.invalid', coachName: 'Coach One',
        startsAt: '2026-04-01T10:00:00Z', meetingKey: 'one-m1', formKey: 'MCM', formTitle: 'MCM', criteria: [] }]);
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
    expect(await screen.findByRole('alert')).toHaveTextContent('Quality data unavailable');
    expect(screen.queryByRole('region', { name: 'Coach effectiveness summary' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByRole('region', { name: 'Coach effectiveness summary' })).toBeInTheDocument();
  });

  it('opens colour details without filtering the dashboard, and exports the selected colour separately', async () => {
    const user = userEvent.setup();
    const records: CoachEffectivenessReview[] = [
      { id: 'first', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-01-01T10:00:00Z', meetingKey: 'm1', formKey: 'MCM', formTitle: 'MCM', criteria: [
        { id: 'planning', label: 'Planning', rating: 'red' }, { id: 'support', label: 'Support', rating: 'amber' },
      ] },
      { id: 'second', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-02-01T10:00:00Z', meetingKey: 'm2', formKey: 'MCM', formTitle: 'MCM', criteria: [
        { id: 'planning', label: 'Planning', rating: 'red' }, { id: 'support', label: 'Support', rating: 'amber' },
      ] },
      { id: 'third', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-03-01T10:00:00Z', meetingKey: 'm3', formKey: 'MCM', formTitle: 'MCM', criteria: [
        { id: 'planning', label: 'Planning', rating: 'amber' }, { id: 'support', label: 'Support', rating: 'green' },
      ] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
    const red = await screen.findByRole('button', { name: /Open red ratings details/ });
    const amber = screen.getByRole('button', { name: /Open amber ratings details/ });
    expect(screen.getByRole('heading', { name: 'Red, Amber and Green by month' })).toBeInTheDocument();
    const monthlyCounts = screen.getByRole('table', { name: 'Monthly Red Amber and Green counts' });
    expect(within(monthlyCounts).getByRole('row', { name: 'Mar 2026 0 1 1' })).toBeInTheDocument();

    await user.click(red);
    const redDialog = screen.getByRole('dialog', { name: 'Red ratings details' });
    expect(within(redDialog).getByText(/MCM: 2 of 6 assessed/)).toBeInTheDocument();
    expect(within(redDialog).getByRole('table', { name: 'Rating details by month' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Red, Amber and Green by month' })).toBeInTheDocument();
    expect(within(monthlyCounts).getByRole('row', { name: 'Mar 2026 0 1 1' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Close Red ratings details' }));
    await user.click(screen.getByRole('button', { name: /Open recurring issues report/ }));
    const recurringTable = within(screen.getByRole('dialog', { name: 'Recurring issues report' })).getByRole('table', { name: 'Recurring criteria' });
    expect(within(recurringTable).getAllByRole('row')).toHaveLength(3);
    expect(within(recurringTable).getByText('Planning')).toBeInTheDocument();
    expect(within(recurringTable).getByText('Support')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Close Recurring issues report' }));

    await user.click(amber);
    expect(screen.getByRole('dialog', { name: 'Amber ratings details' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Export amber report as PDF' }));
    await waitFor(() => expect(downloadCoachEffectivenessReportPdf).toHaveBeenLastCalledWith(
      [expect.objectContaining({ rating: 'Amber', report: expect.objectContaining({ flagged: 3 }) })],
      expect.objectContaining({ rating: 'Amber' }),
    ));
    await user.click(screen.getByRole('button', { name: 'Close Amber ratings details' }));
    await user.click(screen.getByRole('button', { name: 'Export report' }));
    await waitFor(() => expect(downloadCoachEffectivenessReportPdf).toHaveBeenLastCalledWith(
      [expect.objectContaining({ rating: 'Red' }), expect.objectContaining({ rating: 'Amber' })],
      expect.objectContaining({ rating: 'Red and Amber separately' }),
    ));
    expect(screen.getByRole('heading', { name: 'Red, Amber and Green by month' })).toBeInTheDocument();
    expect(within(monthlyCounts).getByRole('row', { name: 'Mar 2026 0 1 1' })).toBeInTheDocument();
  });

  it('keeps Amber to Red declines in the monthly trend when Red details are open', async () => {
    const user = userEvent.setup();
    const records: CoachEffectivenessReview[] = [
      { id: 'first', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-01-01T10:00:00Z', meetingKey: 'm1', formKey: 'MCM', formTitle: 'MCM', criteria: [
        { id: 'planning', label: 'Planning', rating: 'red' }, { id: 'support', label: 'Support', rating: 'amber' },
      ] },
      { id: 'second', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-02-01T10:00:00Z', meetingKey: 'm2', formKey: 'MCM', formTitle: 'MCM', criteria: [
        { id: 'planning', label: 'Planning', rating: 'amber' }, { id: 'support', label: 'Support', rating: 'red' },
      ] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
    const trend = await screen.findByRole('region', { name: 'Coach improvement trend chart' });
    const trendData = within(trend).getByRole('table', { name: 'Monthly improvement and decline data' });
    const monthlyRow = 'Feb 2026 2 1 (50%) 1 (50%) 0 (0.0%)';
    expect(within(trendData).getByRole('row', { name: monthlyRow })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Open red ratings details/ }));
    expect(within(trendData).getByRole('row', { name: monthlyRow })).toBeInTheDocument();
    expect(screen.getByRole('dialog', { name: 'Red ratings details' })).toBeInTheDocument();
  });

  it('filters cards, charts, recurring issues, tickets and PDF by business month', async () => {
    const user = userEvent.setup();
    const records: CoachEffectivenessReview[] = [
      { id: 'jan', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-01-31T10:00:00Z', meetingKey: 'm1', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
      { id: 'feb', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-02-01T10:00:00Z', meetingKey: 'm2', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'amber' }] },
      { id: 'mar', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-03-01T10:00:00Z', meetingKey: 'm3', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    vi.mocked(allQualityReviewTickets).mockResolvedValue(ticketed(['jan', 'T-JAN'], ['feb', 'T-FEB'], ['mar', 'T-MAR']));
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
    const summary = await screen.findByRole('region', { name: 'Coach effectiveness summary' });
    const month = screen.getByRole('combobox', { name: 'Month' });
    expect(within(month).getAllByRole('option').map((option) => option.textContent))
      .toEqual(['All months', 'Mar 2026', 'Feb 2026', 'Jan 2026']);
    await user.selectOptions(month, '2026-02');
    expect(within(summary).getByText('Meetings reviewed').parentElement).toHaveTextContent('1');
    expect(within(summary).getByText('Red ratings').parentElement).toHaveTextContent('0');
    expect(within(summary).getByText('Amber ratings').parentElement).toHaveTextContent('1');
    expect(within(summary).getByText('Recurring issues').parentElement).toHaveTextContent('1');
    const trendData = screen.getByRole('table', { name: 'Monthly improvement and decline data' });
    expect(within(trendData).getByRole('row', { name: 'Feb 2026 1 1 (100%) 0 (0%) 0 (0.0%)' })).toBeInTheDocument();
    const febTickets = await screen.findByRole('table', { name: 'Quality ticket reviews' });
    expect(within(febTickets).getAllByRole('row')).toHaveLength(2);
    expect(febTickets).toHaveTextContent('T-FEB · Open');
    await user.click(screen.getByRole('button', { name: 'Export report' }));
    await waitFor(() => expect(downloadCoachEffectivenessReportPdf).toHaveBeenLastCalledWith(
      [expect.objectContaining({ rating: 'Red', report: expect.objectContaining({ meetings: 1, flagged: 0 }) }),
        expect.objectContaining({ rating: 'Amber', report: expect.objectContaining({ meetings: 1, flagged: 1 }) })],
      expect.objectContaining({ month: 'Feb 2026' }),
    ));
    await user.selectOptions(month, '2026-03');
    expect(within(trendData).getByRole('row', { name: 'Mar 2026 1 0 (0%) 1 (100%) 0 (0.0%)' })).toBeInTheDocument();
    await user.selectOptions(month, '');
    expect(within(summary).getByText('Meetings reviewed').parentElement).toHaveTextContent('3');
  });

  it('filters the page by form and criterion while repeat rate uses all coach meetings', async () => {
    const user = userEvent.setup();
    const records: CoachEffectivenessReview[] = [
      { id: 'mcm-1', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-01-01T10:00:00Z', meetingKey: 'm1', formKey: 'MCM', formTitle: 'Monthly form', criteria: [
        { id: 'planning', label: 'Planning', rating: 'red' }, { id: 'support', label: 'Support', rating: 'green' },
      ] },
      { id: 'mcm-2', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-02-01T10:00:00Z', meetingKey: 'm2', formKey: 'MCM', formTitle: 'Monthly form', criteria: [
        { id: 'planning', label: 'Planning', rating: 'amber' }, { id: 'support', label: 'Support', rating: 'green' },
      ] },
      { id: 'other-1', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-03-01T10:00:00Z', meetingKey: 'm3', formKey: 'OTHER', formTitle: 'Other form', criteria: [
        { id: 'planning', label: 'Planning', rating: 'red' },
      ] },
      { id: 'other-2', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-04-01T10:00:00Z', meetingKey: 'm4', formKey: 'OTHER', formTitle: 'Other form', criteria: [
        { id: 'planning', label: 'Planning', rating: 'green' },
      ] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    vi.mocked(allQualityReviewTickets).mockResolvedValue(ticketed(['mcm-1', 'T-1'], ['mcm-2', 'T-2'], ['other-1', 'T-3']));
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);

    const summary = await screen.findByRole('region', { name: 'Coach effectiveness summary' });
    expect(screen.queryByRole('heading', { name: 'Meeting quality review report' })).not.toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Recurring criteria' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Open recurring issues report/ }));
    let table = screen.getByRole('table', { name: 'Recurring criteria' });
    expect(within(table).getByRole('columnheader', { name: 'Times this issue repeated' })).toBeInTheDocument();
    expect(within(table).getByRole('columnheader', { name: 'Repeat rate' })).toBeInTheDocument();
    expect(within(table).getAllByRole('row')[1]).toHaveTextContent('25%');
    await user.click(screen.getByRole('button', { name: 'Close Recurring issues report' }));

    await user.selectOptions(screen.getByRole('combobox', { name: 'Form' }), 'MCM');
    expect(within(summary).getByText('Meetings reviewed').parentElement).toHaveTextContent('2');
    await user.click(screen.getByRole('button', { name: 'Export report' }));
    await waitFor(() => expect(downloadCoachEffectivenessReportPdf).toHaveBeenCalledWith(
      [expect.objectContaining({ rating: 'Red', report: expect.objectContaining({ meetings: 2, assessed: 4, flagged: 1 }) }),
        expect.objectContaining({ rating: 'Amber', report: expect.objectContaining({ meetings: 2, assessed: 4, flagged: 1 }) })],
      expect.objectContaining({ form: 'Monthly form', criterion: 'All criteria', rating: 'Red and Amber separately' }),
    ));
    await user.click(screen.getByRole('button', { name: /Open recurring issues report/ }));
    table = screen.getByRole('table', { name: 'Recurring criteria' });
    expect(within(table).getAllByRole('row')[1]).toHaveTextContent('25%');
    await user.click(screen.getByRole('button', { name: 'Close Recurring issues report' }));
    expect(within(screen.getByRole('table', { name: 'Quality ticket reviews' })).getAllByRole('row')).toHaveLength(3);

    await user.selectOptions(screen.getByRole('combobox', { name: 'Criterion' }), 'MCM\u0000support');
    expect(within(summary).getByText('Red ratings').parentElement).toHaveTextContent('0');
    await user.click(screen.getByRole('button', { name: 'Export report' }));
    await waitFor(() => expect(downloadCoachEffectivenessReportPdf).toHaveBeenLastCalledWith(
      [expect.objectContaining({ rating: 'Red', report: expect.objectContaining({ meetings: 2, assessed: 2, flagged: 0 }) }),
        expect.objectContaining({ rating: 'Amber', report: expect.objectContaining({ meetings: 2, assessed: 2, flagged: 0 }) })],
      expect.objectContaining({ form: 'Monthly form', criterion: 'Support', rating: 'Red and Amber separately' }),
    ));
    expect(screen.getByRole('button', { name: 'Open recurring issues report, 0 issues' })).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Quality ticket reviews' })).not.toBeInTheDocument();

    await user.selectOptions(screen.getByRole('combobox', { name: 'Form' }), 'OTHER');
    expect(screen.getByRole('combobox', { name: 'Criterion' })).toHaveValue('');
    expect(within(summary).getByText('Meetings reviewed').parentElement).toHaveTextContent('2');
    expect(screen.getByRole('button', { name: 'Open recurring issues report, 0 issues' })).toBeInTheDocument();
  });

  it('paginates recurring criteria and starts at page one after coach changes', async () => {
    const user = userEvent.setup();
    const redCriteria = Array.from({ length: 12 }, (_, index) => ({
      id: `criterion-${index + 1}`, label: `Criterion ${index + 1}`, rating: 'red' as const,
    }));
    const criteria = [...redCriteria, { id: 'amber', label: 'Amber criterion', rating: 'amber' as const }];
    const records: CoachEffectivenessReview[] = [
      { id: 'one-1', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-01-01T10:00:00Z', meetingKey: 'one-m1', formKey: 'MCM', formTitle: 'MCM', criteria },
      { id: 'one-2', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-02-01T10:00:00Z', meetingKey: 'one-m2', formKey: 'MCM', formTitle: 'MCM', criteria },
      { id: 'two-1', coachEmail: 'two@example.invalid', coachName: 'Coach Two', startsAt: '2026-03-01T10:00:00Z', meetingKey: 'two-m1', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'other', label: 'Other criterion', rating: 'red' }] },
      { id: 'two-2', coachEmail: 'two@example.invalid', coachName: 'Coach Two', startsAt: '2026-04-01T10:00:00Z', meetingKey: 'two-m2', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'other', label: 'Other criterion', rating: 'red' }] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);

    await user.click(await screen.findByRole('button', { name: /Open recurring issues report/ }));
    let pages = screen.getByRole('navigation', { name: 'Recurring criteria pages' });
    let table = screen.getByRole('table', { name: 'Recurring criteria' });
    expect(within(table).getAllByRole('row')).toHaveLength(11);
    expect(within(pages).getByText('Page 1 of 2')).toBeInTheDocument();
    expect(within(pages).getByRole('button', { name: 'Previous' })).toBeDisabled();
    expect(within(table).queryByText('Criterion 12')).not.toBeInTheDocument();

    await user.click(within(pages).getByRole('button', { name: 'Next' }));
    expect(within(table).getAllByRole('row')).toHaveLength(5);
    expect(within(table).getByText('Criterion 12')).toBeInTheDocument();
    expect(within(pages).getByText('Showing 11–14 of 14')).toBeInTheDocument();
    expect(within(pages).getByRole('button', { name: 'Next' })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Close Recurring issues report' }));
    await user.click(screen.getByRole('button', { name: /Open amber ratings details/ }));
    await user.click(screen.getByRole('button', { name: 'Close Amber ratings details' }));
    await user.click(screen.getByRole('button', { name: /Open recurring issues report/ }));
    pages = screen.getByRole('navigation', { name: 'Recurring criteria pages' });
    expect(within(pages).getByText('Page 1 of 2')).toBeInTheDocument();
    table = screen.getByRole('table', { name: 'Recurring criteria' });
    expect(within(table).getAllByRole('row')).toHaveLength(11);
    expect(within(table).queryByText('Amber criterion')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Close Recurring issues report' }));
    await user.selectOptions(screen.getByRole('combobox', { name: 'Coach' }), 'two@example.invalid');
    await user.click(screen.getByRole('button', { name: /Open recurring issues report/ }));
    expect(screen.queryByRole('navigation', { name: 'Recurring criteria pages' })).not.toBeInTheDocument();
    table = screen.getByRole('table', { name: 'Recurring criteria' });
    expect(within(table).getAllByRole('row')).toHaveLength(2);
    expect(within(table).getByText('Other criterion')).toBeInTheDocument();
  });

  it('lists only flagged reviews that have a ticket and links to each ticket page', async () => {
    const user = userEvent.setup();
    const records: CoachEffectivenessReview[] = [
      { id: 'untracked-red', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-04-01T10:00:00Z', meetingKey: 'm4', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
      { id: 'red-review', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-01-01T10:00:00Z', meetingKey: 'm1', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
      { id: 'amber-review', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-02-01T10:00:00Z', meetingKey: 'm2', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'amber' }] },
      { id: 'green-review', coachEmail: 'one@example.invalid', coachName: 'Coach One', startsAt: '2026-03-01T10:00:00Z', meetingKey: 'm3', formKey: 'MCM', formTitle: 'MCM', criteria: [{ id: 'planning', label: 'Planning', rating: 'green' }] },
    ];
    vi.mocked(coachEffectivenessReviews).mockResolvedValue(records);
    vi.mocked(allQualityReviewTickets).mockResolvedValue(ticketed(['red-review', 'RED-1'], ['amber-review', 'AMBER-1']));
    render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);

    const table = await screen.findByRole('table', { name: 'Quality ticket reviews' });
    await waitFor(() => expect(within(table).getByText('AMBER-1 · Open')).toBeInTheDocument());
    // The Red review without a ticket is not listed.
    expect(within(table).getAllByRole('row')).toHaveLength(3);
    expect(within(table).queryByText('No ticket')).not.toBeInTheDocument();
    expect(allQualityReviewTickets).toHaveBeenCalled();
    expect(screen.getByRole('region', { name: 'Coach improvement trend chart' })).toBeInTheDocument();
    expect(within(table).getAllByRole('link', { name: 'Manage ticket' })[0])
      .toHaveAttribute('href', '/curriculum/quality-demo?view=tickets&review=amber-review');
    await user.click(screen.getByRole('button', { name: /Open red ratings details/ }));
    expect(screen.getByRole('dialog', { name: 'Red ratings details' })).toBeInTheDocument();
    expect(within(table).getAllByRole('row')).toHaveLength(3);
    expect(within(table).getByText('AMBER-1 · Open')).toBeInTheDocument();
  });
});
