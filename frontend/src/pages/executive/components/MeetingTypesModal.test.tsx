import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { QualityRecord } from '@/types/qms';
import { qualityReviewTickets } from '@/api/coachingQualityReviews';
import MeetingTypesModal from './MeetingTypesModal';

vi.mock('@/api/coachingQualityReviews', () => ({
  qualityReviewTickets: vi.fn(), qualityReviewTicketDetail: vi.fn(), updateQualityReviewTicket: vi.fn(),
}));

const audit = (id: string, formId: string, formName: string) => ({
  id, formId, formName, category: 'Quality Audit', reviewStatus: 'completed',
  learnerName: `Learner ${id}`, subjectName: 'Synthetic Coach', auditor: 'Synthetic Reviewer', assessedOn: '2026-11-30',
}) as QualityRecord;
const ticket = (status: string) => ({
  id: 'ticket', publicId: 'KBC-000001', status, assignedTo: '', assignedAccountId: null,
  notesCount: 0, lastUpdate: '', version: 'a'.repeat(64), syncPending: false, notes: [],
});

afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('opens a Quality audit and ticket table inside the same modal', async () => {
  vi.mocked(qualityReviewTickets).mockResolvedValue({ one: ticket('Open'), two: ticket('Closed') });
  render(<MeetingTypesModal records={[
    audit('one', 'MCM', 'Monthly Coaching'), audit('two', 'MCM', 'Monthly Coaching'),
    audit('three', 'PR', 'Progress Review'),
    { ...audit('draft', 'MCM', 'Monthly Coaching'), reviewStatus: 'draft' },
  ]} onClose={vi.fn()} />);
  expect(await screen.findByText('1 open · 1 closed Quality tickets')).toBeInTheDocument();
  expect(screen.getByText('0 open · 0 closed Quality tickets')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Monthly Coaching/ }));
  expect(screen.getByRole('dialog', { name: 'Monthly Coaching' })).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Completed quality audits table' })).toHaveTextContent('Learner one');
  expect(screen.getByRole('region', { name: 'Completed quality audits table' })).not.toHaveTextContent('Learner draft');
  expect(screen.getAllByRole('button', { name: 'Manage ticket' })).toHaveLength(2);
  expect(screen.getAllByRole('button', { name: /Change assignment for quality audit/ })).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: '← Meeting types' }));
  expect(screen.getByRole('dialog', { name: 'Meeting types' })).toBeInTheDocument();
  expect(qualityReviewTickets).toHaveBeenCalledWith(['one', 'three', 'two']);
});

it('shows an explicit unavailable state when ticket counts fail', async () => {
  vi.mocked(qualityReviewTickets).mockRejectedValue(new Error('Unavailable'));
  render(<MeetingTypesModal records={[audit('one', 'MCM', 'Monthly Coaching')]} onClose={vi.fn()} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Quality ticket counts are unavailable');
  expect(screen.getByText('Ticket count unavailable')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Monthly Coaching/ }));
  expect(screen.getByRole('region', { name: 'Completed quality audits table' })).toHaveTextContent('Unavailable');
});
