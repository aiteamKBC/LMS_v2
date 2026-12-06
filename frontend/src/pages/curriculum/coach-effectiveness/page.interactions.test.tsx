import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { PropsWithChildren } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import { coachEffectivenessReviews, qualityReviewTickets, type CoachEffectivenessReview } from '@/api/coachingQualityReviews';
import CoachEffectivenessPage from './page';

const renders = vi.hoisted(() => ({ shell: 0, bars: 0, lines: 0 }));
vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: PropsWithChildren) => <div>{children}</div>,
  BarChart: ({ children }: PropsWithChildren) => { renders.bars += 1; return <div>{children}</div>; },
  LineChart: ({ children }: PropsWithChildren) => { renders.lines += 1; return <div>{children}</div>; },
  PieChart: ({ children }: PropsWithChildren) => <div>{children}</div>, Pie: ({ children }: PropsWithChildren) => <div>{children}</div>,
  CartesianGrid: () => null, Cell: () => null, Line: () => null, Bar: () => null,
  Tooltip: () => null, XAxis: () => null, YAxis: () => null,
}));
vi.mock('@/components/feature/WorkspaceShell', () => ({
  WorkspaceShell: ({ children }: PropsWithChildren) => { renders.shell += 1; return <div>{children}</div>; },
}));
vi.mock('@/api/coachingQualityReviews', async () => {
  const actual = await vi.importActual<typeof import('@/api/coachingQualityReviews')>('@/api/coachingQualityReviews');
  return { ...actual, coachEffectivenessReviews: vi.fn(), qualityReviewTickets: vi.fn() };
});
vi.mock('./reportPdf', () => ({ downloadCoachEffectivenessReportPdf: vi.fn() }));

beforeEach(() => { renders.shell = 0; renders.bars = 0; renders.lines = 0; });

it('does not redraw the charts when opening and closing a report or exporting a PDF', async () => {
  const reviews: CoachEffectivenessReview[] = [
    { id: 'first', coachEmail: 'coach@example.invalid', coachName: 'Synthetic coach', startsAt: '2026-01-01T10:00:00Z',
      meetingKey: 'm1', formKey: 'MCM', formTitle: 'Monthly form', criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }] },
    { id: 'second', coachEmail: 'coach@example.invalid', coachName: 'Synthetic coach', startsAt: '2026-02-01T10:00:00Z',
      meetingKey: 'm2', formKey: 'MCM', formTitle: 'Monthly form', criteria: [{ id: 'planning', label: 'Planning', rating: 'amber' }] },
  ];
  vi.mocked(coachEffectivenessReviews).mockResolvedValue(reviews);
  vi.mocked(qualityReviewTickets).mockResolvedValue({});
  const user = userEvent.setup();
  render(<MemoryRouter><CoachEffectivenessPage /></MemoryRouter>);
  await screen.findByRole('region', { name: 'Coach improvement trend chart' });
  await waitFor(() => expect(renders).toEqual({ shell: 1, bars: 2, lines: 1 }));

  await user.click(screen.getByRole('button', { name: /Open recurring issues report/ }));
  expect(screen.getByRole('dialog', { name: 'Recurring issues report' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Close Recurring issues report' }));
  await user.click(screen.getByRole('button', { name: 'Export report' }));

  expect(renders).toEqual({ shell: 1, bars: 2, lines: 1 });
  await user.click(screen.getByRole('button', { name: /Open red ratings details/ }));
  expect(screen.getByRole('dialog', { name: 'Red ratings details' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Red, Amber and Green by meeting' })).toBeInTheDocument();
  expect(renders).toEqual({ shell: 1, bars: 2, lines: 1 });
  await user.click(screen.getByRole('button', { name: 'Close Red ratings details' }));
  expect(renders).toEqual({ shell: 1, bars: 2, lines: 1 });
  expect(coachEffectivenessReviews).toHaveBeenCalledTimes(1);
});
