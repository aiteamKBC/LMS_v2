import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { allQualityReviewTickets, qualityReviewTickets, type QualityReviewTicketListItem } from '@/api/coachingQualityReviews';
import { curriculumNavItems } from '@/mocks/navigation';
import { loadQualityAuditRecordsForTickets } from '@/pages/executive/qualityData';
import type { QualityRecord } from '@/types/qms';
import QualityTicketsPage from './page';

vi.mock('@/api/coachingQualityReviews', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/api/coachingQualityReviews')>(),
  allQualityReviewTickets: vi.fn(),
  qualityReviewTickets: vi.fn(),
}));
vi.mock('@/pages/executive/qualityData', () => ({ loadQualityAuditRecordsForTickets: vi.fn() }));
vi.mock('@/pages/dashboard/components/FeedbackTicketPanel', () => ({
  default: ({ reviewId, onDirtyChange }: { reviewId: string; onDirtyChange: (value: boolean) => void }) =>
    <section aria-label="Quality ticket management">Ticket detail for {reviewId}
      <button type="button" onClick={() => onDirtyChange(true)}>Edit ticket</button>
    </section>,
}));

const item = (reviewId: string, status: string, reviewStatus: 'draft' | 'completed' = 'completed'): QualityReviewTicketListItem => ({
  reviewId, formTitle: 'Monthly Coaching', coachName: 'Synthetic Coach', learnerName: `Learner ${reviewId}`,
  meetingStartsAt: '2026-11-30T10:00:00Z', requestedAt: '2026-12-01T10:00:00Z',
  ticket: { id: `ticket-${reviewId}`, publicId: `KBC-${reviewId}`, status, assignedTo: '',
    assignedAccountId: null, notesCount: 0, lastUpdate: '', version: 'v', syncPending: false,
    reviewStatus, redCleared: reviewStatus === 'draft', concernCleared: reviewStatus === 'draft' },
});

beforeEach(() => {
  vi.mocked(loadQualityAuditRecordsForTickets).mockResolvedValue([]);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const audit = (id: string, reviewStatus: 'completed' | 'draft'): QualityRecord => ({
  id, reviewStatus, formName: 'Monthly Coaching', subjectName: 'Synthetic Coach',
  learnerName: `Learner ${id}`, auditor: 'Synthetic Reviewer', assessedOn: '2026-12-01',
  ratingCounts: { red: id === 'red' ? 1 : 0, amber: id === 'amber' ? 1 : 0,
    green: id === 'green' ? 1 : 0, gold: 0, na: 0 },
} as QualityRecord);

it('lists linked tickets, filters them, and opens the selected ticket on its own page', async () => {
  const user = userEvent.setup();
  vi.mocked(allQualityReviewTickets).mockResolvedValue([item('one', 'Open'), item('two', 'Closed', 'draft')]);
  const qualitySection = curriculumNavItems.find((entry) => entry.id === 'curriculum-coaching-recordings');
  expect(qualitySection?.children?.find((entry) => entry.id === 'curriculum-quality-tickets')).toBeUndefined();

  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);
  const list = await screen.findByRole('region', { name: 'Quality ticket list' });
  expect(within(list).getByText('1–2 of 2 matching · 2 in this view')).toBeInTheDocument();
  expect(screen.getByRole('group', { name: 'Review RAG filters' })).toBeInTheDocument();
  expect(screen.getByRole('group', { name: 'Internal note filters' })).toBeInTheDocument();
  expect(within(list).getByRole('table', { name: 'Quality tickets table' })).toBeInTheDocument();
  expect(within(list).getAllByRole('link', { name: 'Open ticket' })).toHaveLength(2);
  expect(within(list).getByRole('columnheader', { name: 'Review' })).toBeInTheDocument();
  expect(within(list).getByRole('link', { name: 'Open Quality review for Learner one' })).toHaveAttribute('href', '/curriculum/coaching-recordings/reviews?review=one');
  expect(within(list).getByRole('link', { name: 'Open Quality review for Learner two' })).toHaveTextContent('Review');

  expect(screen.queryByLabelText('Ticket status summary')).not.toBeInTheDocument();
  expect(within(list).getAllByRole('link', { name: 'Open ticket' })).toHaveLength(2);
  await user.click(within(screen.getByRole('group', { name: 'Ticket view filters' })).getByRole('button', { name: 'Closed tickets' }));
  expect(within(list).getByText('1–1 of 1 matching · 1 in this view')).toBeInTheDocument();
  expect(within(list).queryByText('KBC-one')).not.toBeInTheDocument();
  await user.click(within(list).getByRole('link', { name: 'Open ticket' }));
  expect(await screen.findByRole('region', { name: 'Quality ticket management' })).toHaveTextContent('Ticket detail for two');
  expect(screen.queryByRole('region', { name: 'Quality ticket list' })).not.toBeInTheDocument();
  expect(screen.getByRole('note')).toHaveTextContent('currently has no Red or Amber rating');
  expect(screen.getByRole('link', { name: 'View review' })).toHaveAttribute('href', '/curriculum/coaching-recordings/reviews?review=two');

  await user.click(screen.getByRole('link', { name: 'All tickets' }));
  await user.type(screen.getByRole('searchbox', { name: 'Search tickets and reviews' }), 'missing');
  expect(screen.getByText('No Quality tickets match these filters.')).toBeInTheDocument();
});

it('loads a direct ticket link and reports list failures', async () => {
  vi.mocked(allQualityReviewTickets).mockResolvedValueOnce([item('one', 'Open')]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets&review=one']}><QualityTicketsPage /></MemoryRouter>);
  expect(await screen.findByRole('region', { name: 'Quality ticket management' })).toHaveTextContent('Ticket detail for one');

  vi.mocked(allQualityReviewTickets).mockRejectedValueOnce(new Error('Ticket list unavailable'));
  await userEvent.setup().click(screen.getByRole('link', { name: 'All tickets' }));
  await userEvent.setup().click(screen.getByRole('button', { name: 'Refresh' }));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Ticket list unavailable'));
});

it('shows Executive reviews without tickets, including Amber and Green, without offering ticket management', async () => {
  const user = userEvent.setup();
  vi.mocked(allQualityReviewTickets).mockResolvedValue([item('red', 'Open')]);
  vi.mocked(loadQualityAuditRecordsForTickets).mockResolvedValue([
    audit('red', 'completed'), audit('amber', 'completed'), audit('green', 'completed'), audit('draft', 'draft'),
  ]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);

  await user.click(await screen.findByRole('button', { name: /Without a ticket/ }));
  const list = screen.getByRole('region', { name: 'Reviews without tickets' });
  expect(within(list).getByText('1–2 of 2 matching · 2 in this view')).toBeInTheDocument();
  expect(within(list).getByText('Learner amber')).toBeInTheDocument();
  expect(within(list).getByText('Learner green')).toBeInTheDocument();
  expect(within(list).getByText('amber')).toBeInTheDocument();
  expect(within(list).getByText('green')).toBeInTheDocument();
  expect(within(list).queryByText('Learner red')).not.toBeInTheDocument();
  expect(within(list).queryByRole('link', { name: 'Open ticket' })).not.toBeInTheDocument();
  expect(within(list).getAllByRole('link', { name: /^Open Quality review for/ })).toHaveLength(2);
  expect(within(list).getByRole('link', { name: 'Open Quality review for Learner amber' })).toHaveAttribute('href', '/curriculum/coaching-recordings/reviews?review=amber');
  expect(qualityReviewTickets).not.toHaveBeenCalled();
});

it('paginates tickets and completed reviews after filtering the full list', async () => {
  const user = userEvent.setup();
  vi.mocked(allQualityReviewTickets).mockResolvedValue(
    Array.from({ length: 21 }, (_, index) => item(`ticket-${index + 1}`, 'Open')),
  );
  vi.mocked(loadQualityAuditRecordsForTickets).mockResolvedValue([
    audit('missing-one', 'completed'), audit('missing-two', 'completed'),
  ]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);

  const list = await screen.findByRole('region', { name: 'Quality ticket list' });
  const table = within(list).getByRole('table', { name: 'Quality tickets table' });
  expect(within(table).getAllByRole('row')).toHaveLength(21);
  expect(within(list).getByText('1–20 of 21 matching · 21 in this view')).toBeInTheDocument();
  expect(within(table).queryByText('KBC-ticket-21')).not.toBeInTheDocument();

  const bottom = within(list).getByRole('navigation', { name: 'Bottom ticket pagination' });
  await user.click(within(bottom).getByRole('button', { name: 'Next page' }));
  expect(within(table).getAllByRole('row')).toHaveLength(2);
  expect(within(table).getByText('KBC-ticket-21')).toBeInTheDocument();
  expect(within(list).getByText('21–21 of 21 matching · 21 in this view')).toBeInTheDocument();
  expect(within(bottom).getByRole('button', { name: 'Next page' })).toBeDisabled();

  const search = screen.getByRole('searchbox', { name: 'Search tickets and reviews' });
  await user.type(search, 'ticket-3');
  expect(within(table).getByText('KBC-ticket-3')).toBeInTheDocument();
  expect(within(list).getByText('1–1 of 1 matching · 21 in this view')).toBeInTheDocument();
  await user.clear(search);
  expect(within(list).getByText('1–20 of 21 matching · 21 in this view')).toBeInTheDocument();
  await user.click(within(bottom).getByRole('button', { name: 'Next page' }));

  const views = screen.getByRole('group', { name: 'Ticket view filters' });
  await user.click(within(views).getByRole('button', { name: 'All completed reviews' }));
  const reviews = screen.getByRole('region', { name: 'Completed reviews' });
  const reviewsTable = within(reviews).getByRole('table', { name: 'Completed reviews table' });
  expect(within(reviews).getByText('1–20 of 23 matching · 23 in this view')).toBeInTheDocument();
  await user.click(within(within(reviews).getByRole('navigation', { name: 'Top ticket pagination' }))
    .getByRole('button', { name: 'Next page' }));
  expect(within(reviewsTable).getAllByRole('row')).toHaveLength(4);
  expect(within(reviewsTable).getByText('KBC-ticket-21')).toBeInTheDocument();
  expect(within(reviewsTable).getByText('Learner missing-one')).toBeInTheDocument();
  expect(within(reviewsTable).getByText('Learner missing-two')).toBeInTheDocument();

  await user.click(within(views).getByRole('button', { name: 'Without a ticket' }));
  const without = screen.getByRole('region', { name: 'Reviews without tickets' });
  expect(within(without).getByText('1–2 of 2 matching · 2 in this view')).toBeInTheDocument();
  expect(within(without).queryByRole('navigation', { name: 'Top ticket pagination' })).not.toBeInTheDocument();
});

it('does not label completed reviews as ticketless while the ticket index is unavailable', async () => {
  vi.mocked(allQualityReviewTickets).mockRejectedValue(new Error('Ticket index unavailable'));
  vi.mocked(loadQualityAuditRecordsForTickets).mockResolvedValue([audit('red', 'completed')]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);
  await userEvent.setup().click(await screen.findByRole('button', { name: /Without a ticket/ }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Ticket index unavailable');
  expect(screen.queryByRole('table', { name: 'Reviews without tickets table' })).not.toBeInTheDocument();
});

it('limits tickets and reviews without tickets to the selected form, and can clear that filter', async () => {
  const user = userEvent.setup();
  vi.mocked(allQualityReviewTickets).mockResolvedValue([
    item('monthly', 'Open'), { ...item('progress', 'Closed'), formTitle: 'Progress Review' },
  ]);
  vi.mocked(loadQualityAuditRecordsForTickets).mockResolvedValue([
    audit('monthly-review', 'completed'),
    { ...audit('progress-review', 'completed'), formName: 'Progress Review', formId: 'PR' },
  ]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets&form=Progress+Review']}><QualityTicketsPage /></MemoryRouter>);
  const list = await screen.findByRole('region', { name: 'Completed reviews' });
  await waitFor(() => expect(within(list).getByText('1–2 of 2 matching · 2 in this view')).toBeInTheDocument());
  expect(within(list).getByText('KBC-progress')).toBeInTheDocument();
  expect(within(list).queryByText('KBC-monthly')).not.toBeInTheDocument();
  expect(within(list).getByText('Learner progress-review')).toBeInTheDocument();
  expect(screen.getByText('Quality form:')).toHaveTextContent('Progress Review');
  await user.click(screen.getByRole('button', { name: /Without a ticket/ }));
  expect(screen.getByRole('region', { name: 'Reviews without tickets' })).toHaveTextContent('Learner progress-review');
  expect(screen.getByRole('region', { name: 'Reviews without tickets' })).not.toHaveTextContent('Learner monthly-review');
  await user.click(screen.getByRole('link', { name: 'Show all forms' }));
  expect(screen.getByRole('region', { name: 'Reviews without tickets' })).toHaveTextContent('Learner monthly-review');
});

it('asks before leaving a ticket with unsaved changes', async () => {
  const user = userEvent.setup();
  vi.mocked(allQualityReviewTickets).mockResolvedValue([item('one', 'Open')]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets&review=one']}><QualityTicketsPage /></MemoryRouter>);
  await screen.findByRole('region', { name: 'Quality ticket management' });
  await user.click(screen.getByRole('button', { name: 'Edit ticket' }));
  await user.click(screen.getByRole('link', { name: 'All tickets' }));
  expect(screen.getByRole('dialog', { name: 'Unsaved ticket changes' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Stay' }));
  expect(screen.getByRole('region', { name: 'Quality ticket management' })).toBeInTheDocument();
  await user.click(screen.getByRole('link', { name: 'All tickets' }));
  await user.click(screen.getByRole('button', { name: 'Discard and leave' }));
  expect(screen.getByRole('region', { name: 'Quality ticket list' })).toBeInTheDocument();
});

it('keeps an existing ticket Open after its review no longer has Red', async () => {
  vi.mocked(allQualityReviewTickets).mockResolvedValue([item('historical', 'Open', 'draft')]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);
  expect(await screen.findByRole('table', { name: 'Quality tickets table' })).toHaveTextContent('Open');
  expect(screen.getByText('A ticket stays Open until the Quality Team closes it, even if its review no longer has Red or Amber.')).toBeInTheDocument();
  await userEvent.setup().click(screen.getByRole('link', { name: 'Open ticket' }));
  expect(screen.getByRole('note')).toHaveTextContent('currently has no Red or Amber rating');
});

it('filters the table by current review RAG and internal notes', async () => {
  const user = userEvent.setup();
  const amber = item('amber', 'Open');
  amber.ticket.redCleared = true;
  amber.ticket.concernCleared = false;
  amber.ticket.notesCount = 2;
  vi.mocked(allQualityReviewTickets).mockResolvedValue([item('red', 'Open'), amber]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);
  const table = await screen.findByRole('table', { name: 'Quality tickets table' });
  await user.click(within(screen.getByRole('group', { name: 'Review RAG filters' })).getByRole('button', { name: /amber/i }));
  expect(within(table).getByText('KBC-amber')).toBeInTheDocument();
  expect(within(table).queryByText('KBC-red')).not.toBeInTheDocument();
  await user.click(within(screen.getByRole('group', { name: 'Review RAG filters' })).getByRole('button', { name: /All reviews/ }));
  await user.click(within(screen.getByRole('group', { name: 'Internal note filters' })).getByRole('button', { name: /Has notes/ }));
  expect(within(table).getByText('KBC-amber')).toBeInTheDocument();
  expect(within(table).queryByText('KBC-red')).not.toBeInTheDocument();
});

it('shows the attachments and notes added on the ticket in the Evidence column', async () => {
  vi.mocked(allQualityReviewTickets).mockResolvedValue([
    { ...item('files', 'Open'), ticket: { ...item('files', 'Open').ticket, notesCount: 1, filesCount: 2 } },
    item('bare', 'Open'),
  ]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);
  const table = await screen.findByRole('table', { name: 'Quality tickets table' });
  expect(within(table).getByRole('columnheader', { name: 'Evidence' })).toBeInTheDocument();
  const [, filesRow, bareRow] = within(table).getAllByRole('row');
  expect(filesRow).toHaveTextContent('2 attachments');
  expect(filesRow).toHaveTextContent('1 note');
  expect(bareRow).toHaveTextContent('No attachments');
  expect(bareRow).toHaveTextContent('No notes');
});

it('keeps review summaries informational and filters completed reviews using the controls below', async () => {
  const user = userEvent.setup();
  const gold = { ...audit('gold', 'completed'), ratingCounts: { red: 0, amber: 0, green: 0, gold: 2, na: 0 } } as QualityRecord;
  const unrated = { ...audit('unrated', 'completed'), ratingCounts: { red: 0, amber: 0, green: 0, gold: 0, na: 3 } } as QualityRecord;
  vi.mocked(allQualityReviewTickets).mockResolvedValue([item('red', 'Open'), { ...item('cleared', 'Open'),
    ticket: { ...item('cleared', 'Open').ticket, redCleared: true, concernCleared: true } }]);
  vi.mocked(loadQualityAuditRecordsForTickets).mockResolvedValue([audit('green', 'completed'), gold, unrated, audit('amber', 'completed')]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);
  const summary = await screen.findByLabelText('Review rating summary');
  const card = (label: string) => within(summary).getByText(label).parentElement!;
  expect(within(summary).queryByRole('button')).not.toBeInTheDocument();
  // Green + Gold without a ticket, plus one ticketed review whose concerns were cleared.
  await waitFor(() => expect(card('Green')).toHaveTextContent('3'));
  expect(card('Red')).toHaveTextContent('1');
  expect(card('Amber')).toHaveTextContent('1');
  expect(card('All completed reviews')).toHaveTextContent('6');

  for (const label of ['All completed reviews', 'Red', 'Amber', 'Green', 'Without a ticket']) {
    await user.click(card(label));
    expect(within(screen.getByRole('table', { name: 'Quality tickets table' })).getAllByRole('row')).toHaveLength(3);
    expect(card(label)).not.toHaveAttribute('aria-pressed');
  }
  await user.click(within(screen.getByRole('group', { name: 'Ticket view filters' })).getByRole('button', { name: 'All completed reviews' }));
  const ratings = screen.getByRole('group', { name: 'Review RAG filters' });
  await user.click(within(ratings).getByRole('button', { name: /green/i }));
  const table = screen.getByRole('table', { name: 'Completed reviews table' });
  // One cleared ticket plus Green and Gold reviews without a ticket, in one list.
  expect(within(table).getAllByRole('row')).toHaveLength(4);
  expect(within(table).getByText('KBC-cleared')).toBeInTheDocument();
  expect(within(table).getByText('Learner gold')).toBeInTheDocument();
  expect(within(table).queryByText('Learner amber')).not.toBeInTheDocument();

  await user.click(within(ratings).getByRole('button', { name: /red/i }));
  expect(within(screen.getByRole('table', { name: 'Completed reviews table' })).getByText('KBC-red')).toBeInTheDocument();
});

it('shows attention counts without changing the table when an attention card is clicked', async () => {
  const user = userEvent.setup();
  const amber = item('amber', 'Open');
  amber.ticket.redCleared = true;
  amber.ticket.concernCleared = false;
  vi.mocked(allQualityReviewTickets).mockResolvedValue([item('red', 'Open'), amber, item('done', 'Closed')]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);
  const attention = await screen.findByRole('region', { name: 'What needs you now' });
  const red = await within(attention).findByText(/open tickets still have a Red rating/);
  // The closed Red ticket is finished, so it is not asking for attention.
  expect(red).toHaveTextContent('1');
  expect(within(attention).queryByRole('button')).not.toBeInTheDocument();
  expect(within(attention).queryByText('Show')).not.toBeInTheDocument();
  await user.click(within(attention).getByText(/an Amber rating/));
  const table = screen.getByRole('table', { name: 'Quality tickets table' });
  expect(within(table).getByText('KBC-red')).toBeInTheDocument();
  expect(within(table).getByText('KBC-done')).toBeInTheDocument();
  await user.click(within(screen.getByRole('group', { name: 'Ticket view filters' })).getByRole('button', { name: 'Open tickets' }));
  await user.click(within(screen.getByRole('group', { name: 'Review RAG filters' })).getByRole('button', { name: /amber/i }));
  expect(within(table).getByText('KBC-amber')).toBeInTheDocument();
  expect(within(table).queryByText('KBC-red')).not.toBeInTheDocument();
  expect(within(table).queryByText('KBC-done')).not.toBeInTheDocument();
});

it('says when nothing needs attention', async () => {
  vi.mocked(allQualityReviewTickets).mockResolvedValue([item('done', 'Closed')]);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=tickets']}><QualityTicketsPage /></MemoryRouter>);
  expect(await screen.findByText(/Nothing needs you right now/)).toBeInTheDocument();
});
