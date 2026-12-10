import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import type { QualityRecord } from '@/types/qms';
import { qualityReviewTickets } from '@/api/coachingQualityReviews';
import MeetingTypesModal from './MeetingTypesModal';

vi.mock('@/api/coachingQualityReviews', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/coachingQualityReviews')>(),
  qualityReviewTickets: vi.fn(),
}));

const audit = (id: string, formId: string, formName: string) => ({
  id, formId, formName, category: 'Quality Audit', reviewStatus: 'completed',
  learnerName: `Learner ${id}`, subjectName: 'Synthetic Coach', auditor: 'Synthetic Reviewer', assessedOn: '2026-11-30',
}) as QualityRecord;
const ticket = (status: string) => ({
  id: 'ticket', publicId: 'KBC-000001', status, assignedTo: '', assignedAccountId: null,
  notesCount: 0, lastUpdate: '', version: 'a'.repeat(64), syncPending: false, notes: [],
});

function Destination() {
  const location = useLocation();
  return <p role="status">{location.pathname}{location.search}</p>;
}

afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('opens the ticketing page for the selected meeting type on the first click', async () => {
  const user = userEvent.setup();
  vi.mocked(qualityReviewTickets).mockResolvedValue({ one: ticket('Open'), two: ticket('Closed') });
  render(<MemoryRouter initialEntries={['/executive']}><Routes>
    <Route path="/executive" element={<MeetingTypesModal records={[
      audit('one', 'MCM', 'Monthly Coaching'), audit('two', 'FORM_MONTHLY', 'Monthly Coaching Form'),
      audit('three', 'PR', 'Progress Review'), audit('gateway', 'GATEWAY', 'Gateway Review'),
      audit('epa', 'EPA', 'EPA Review'), audit('portfolio', 'PORTFOLIO', 'Portfolio Sampling Feedback Form'),
    ]} onClose={vi.fn()} />} />
    <Route path="/curriculum/quality-demo" element={<Destination />} />
  </Routes></MemoryRouter>);
  expect(await screen.findByText('1 open · 1 closed Quality tickets')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: /Monthly Coaching/ })).toHaveTextContent('2 audits');
  expect(screen.getByRole('link', { name: /Progress Review/ })).toHaveAttribute('href', '/curriculum/quality-demo?view=tickets&form=Progress+Review');
  expect(screen.getByRole('link', { name: /Gateway Review/ })).toHaveAttribute('href', '/curriculum/quality-demo?view=tickets&form=Gateway+Review');
  expect(screen.getByRole('link', { name: /EPA Review/ })).toHaveAttribute('href', '/curriculum/quality-demo?view=tickets&form=EPA+Review');
  expect(screen.getByRole('link', { name: /Portfolio Sampling/ })).toHaveAttribute('href', '/curriculum/quality-demo?view=tickets&form=Portfolio+Sampling+Feedback+Form');
  await user.click(screen.getByRole('link', { name: /Monthly Coaching/ }));
  expect(screen.getByRole('status')).toHaveTextContent('/curriculum/quality-demo?view=tickets&form=Monthly+Coaching');
  expect(qualityReviewTickets).toHaveBeenCalledWith(['epa', 'gateway', 'one', 'portfolio', 'three', 'two']);
});

it('keeps the form link usable when ticket counts cannot load', async () => {
  vi.mocked(qualityReviewTickets).mockRejectedValue(new Error('Unavailable'));
  render(<MemoryRouter><MeetingTypesModal records={[audit('one', 'MCM', 'Monthly Coaching')]} onClose={vi.fn()} /></MemoryRouter>);
  expect(await screen.findByRole('alert')).toHaveTextContent('Quality ticket counts are unavailable');
  expect(screen.getByRole('link', { name: /Monthly Coaching/ })).toHaveAttribute('href', '/curriculum/quality-demo?view=tickets&form=Monthly+Coaching');
});

it('includes a historical ticket even when its review is saved as a draft', async () => {
  vi.mocked(qualityReviewTickets).mockResolvedValue({ draft: { ...ticket('Open'), reviewStatus: 'draft' } });
  render(<MemoryRouter><MeetingTypesModal records={[
    { ...audit('draft', 'MCM', 'Monthly Coaching'), reviewStatus: 'draft' },
  ]} onClose={vi.fn()} /></MemoryRouter>);
  expect(await screen.findByText('1 open · 0 closed Quality ticket')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: /Monthly Coaching/ })).toHaveTextContent('0 audits');
});
