import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { PropsWithChildren } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import { allQualityReviewTickets, coachEffectivenessReviews, type CoachEffectivenessReview } from '@/api/coachingQualityReviews';
import CoachEffectivenessPage from './page';
import { downloadCoachEffectivenessReportPdf } from './reportPdf';

const renders = vi.hoisted(() => ({ shell: 0, bars: 0, pies: 0 }));
vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: PropsWithChildren) => <div>{children}</div>,
  BarChart: ({ children }: PropsWithChildren) => { renders.bars += 1; return <div>{children}</div>; },
  PieChart: ({ children }: PropsWithChildren) => { renders.pies += 1; return <div>{children}</div>; }, Pie: ({ children }: PropsWithChildren) => <div>{children}</div>,
  CartesianGrid: () => null, Cell: () => null, Line: () => null, Bar: () => null,
  Tooltip: () => null, XAxis: () => null, YAxis: () => null,
}));
vi.mock('@/components/feature/WorkspaceShell', () => ({
  WorkspaceShell: ({ children }: PropsWithChildren) => { renders.shell += 1; return <div>{children}</div>; },
}));
vi.mock('@/api/coachingQualityReviews', async () => {
  const actual = await vi.importActual<typeof import('@/api/coachingQualityReviews')>('@/api/coachingQualityReviews');
  return { ...actual, coachEffectivenessReviews: vi.fn(), allQualityReviewTickets: vi.fn() };
});
vi.mock('./reportPdf', () => ({ downloadCoachEffectivenessReportPdf: vi.fn() }));

beforeEach(() => { renders.shell = 0; renders.bars = 0; renders.pies = 0; vi.mocked(downloadCoachEffectivenessReportPdf).mockClear(); });

it('does not redraw the charts when opening and closing a report or exporting a PDF', async () => {
  const reviews: CoachEffectivenessReview[] = [
    { id: 'first', coachEmail: 'coach@example.invalid', coachName: 'Synthetic coach', startsAt: '2026-01-01T10:00:00Z',
      meetingKey: 'm1', formKey: 'MCM', formTitle: 'Monthly form', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
    { id: 'second', coachEmail: 'coach@example.invalid', coachName: 'Synthetic coach', startsAt: '2026-02-01T10:00:00Z',
      meetingKey: 'm2', formKey: 'MCM', formTitle: 'Monthly form', criteria: [{ id: 'planning', label: 'Planning', rating: 'amber' }] },
  ];
  vi.mocked(coachEffectivenessReviews).mockResolvedValue(reviews);
  vi.mocked(allQualityReviewTickets).mockResolvedValue([]);
  const user = userEvent.setup();
  render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
  await screen.findByRole('region', { name: 'Coach improvement trend chart' });
  // Monthly ratings now use HTML bars; improvement uses a pie instead of a line.
  // Keep tracking both Recharts charts to detect redraws during modal actions.
  await waitFor(() => expect(renders).toEqual({ shell: 1, bars: 1, pies: 1 }));

  await user.click(screen.getByRole('button', { name: /Open recurring issues report/ }));
  expect(screen.getByRole('dialog', { name: 'Recurring issues report' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Close Recurring issues report' }));
  await user.click(screen.getByRole('button', { name: 'Export report' }));

  expect(downloadCoachEffectivenessReportPdf).toHaveBeenCalledTimes(1);
  expect(renders).toEqual({ shell: 1, bars: 1, pies: 1 });
  await user.click(screen.getByRole('button', { name: /Open red ratings details/ }));
  expect(screen.getByRole('dialog', { name: 'Red ratings details' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Red, Amber and Green by month' })).toBeInTheDocument();
  expect(renders).toEqual({ shell: 1, bars: 1, pies: 1 });
  await user.click(screen.getByRole('button', { name: 'Close Red ratings details' }));
  expect(renders).toEqual({ shell: 1, bars: 1, pies: 1 });
  expect(coachEffectivenessReviews).toHaveBeenCalledTimes(1);
});

it('shows what needs attention first and every shortcut opens the matching detail', async () => {
  const review = (id: string, coach: string, month: string, rating: 'red' | 'amber' | 'green'): CoachEffectivenessReview => ({
    id, coachEmail: `${coach}@example.invalid`, coachName: `Coach ${coach}`, startsAt: `2026-${month}-01T10:00:00Z`,
    meetingKey: id, formKey: 'MCM', formTitle: 'Monthly form', criteria: [{ id: 'planning', label: 'Planning', rating }] });
  vi.mocked(coachEffectivenessReviews).mockResolvedValue([
    review('a1', 'A', '01', 'red'), review('a2', 'A', '02', 'red'), review('b1', 'B', '01', 'red'), review('b2', 'B', '02', 'green'),
  ]);
  vi.mocked(allQualityReviewTickets).mockResolvedValue(['a1', 'a2', 'b1'].map((reviewId) => ({ reviewId, formTitle: 'Monthly form',
    coachName: 'Coach', learnerName: 'Synthetic Learner', meetingStartsAt: null, requestedAt: '2026-01-01T10:00:00Z',
    ticket: { id: reviewId, publicId: reviewId, status: 'Open', assignedTo: '', assignedAccountId: null, notesCount: 0,
      lastUpdate: '', version: 'v', syncPending: false } })));
  const user = userEvent.setup();
  render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
  const attention = await screen.findByRole('region', { name: 'What needs you now' });
  expect(attention).toHaveTextContent('Coach A has the most Red ratings (2). Start here.');
  await waitFor(() => expect(attention).toHaveTextContent('3open Quality tickets to follow up'));

  await user.click(screen.getByRole('button', { name: /Show issues that keep coming back/ }));
  expect(screen.getByRole('dialog', { name: 'Recurring issues report' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Close Recurring issues report' }));

  await user.click(screen.getByRole('button', { name: 'Show only Coach A: most Red ratings, 2' }));
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Coach' })).toHaveValue('a@example.invalid'));
  // With one coach chosen, the strip stops pointing at a coach to start with.
  await waitFor(() => expect(screen.queryByRole('button', { name: /most Red ratings/ })).not.toBeInTheDocument());
  expect(screen.getByRole('button', { name: /Go to coaches to support, 2 meetings reviewed/ })).toBeInTheDocument();
});
