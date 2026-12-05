import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { QualityRecord } from '@/types/qms';
import { qualityReviewTickets } from '@/api/coachingQualityReviews';
import MeetingTypesModal from './MeetingTypesModal';

vi.mock('@/api/coachingQualityReviews', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/coachingQualityReviews')>(),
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
  expect(qualityReviewTickets).toHaveBeenCalledWith(['draft', 'one', 'three', 'two']);
});

it('shows an explicit unavailable state when ticket counts fail', async () => {
  vi.mocked(qualityReviewTickets).mockRejectedValue(new Error('Unavailable'));
  render(<MeetingTypesModal records={[audit('one', 'MCM', 'Monthly Coaching')]} onClose={vi.fn()} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Quality ticket counts are unavailable');
  expect(screen.getByText('Ticket count unavailable')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Monthly Coaching/ }));
  expect(screen.getByRole('region', { name: 'Completed quality audits table' })).toHaveTextContent('Unavailable');
});

it('groups forms by their label, pluralises, and counts syncing tickets the same way as the table', async () => {
  vi.mocked(qualityReviewTickets).mockResolvedValue({
    one: ticket('Open'), two: { ...ticket('Pending synchronization'), automationPending: true, syncPending: true },
  });
  render(<MeetingTypesModal records={[
    audit('one', 'MCM', 'Monthly Coaching'), audit('two', 'FORM_MONTHLY', 'Monthly Coaching Form'),
    audit('three', 'PR', 'Progress Review'),
  ]} onClose={vi.fn()} />);
  expect(await screen.findByText('1 open · 0 closed · 1 syncing Quality tickets')).toBeInTheDocument();
  expect(screen.getAllByRole('button', { name: /Monthly Coaching/ })).toHaveLength(1);
  expect(screen.getByRole('button', { name: /Monthly Coaching/ })).toHaveTextContent('2 audits');
  expect(screen.getByRole('button', { name: /Progress Review/ })).toHaveTextContent('1 audit');
  expect(screen.getByRole('button', { name: /Progress Review/ })).not.toHaveTextContent('1 audits');
  fireEvent.click(screen.getByRole('button', { name: /Monthly Coaching/ }));
  expect(screen.getByRole('button', { name: /Open tickets/ })).toHaveTextContent('1');
  expect(screen.getByRole('button', { name: /Syncing tickets/ })).toHaveTextContent('1');
});

it('shows one unavailable ticket without hiding the other counts', async () => {
  vi.mocked(qualityReviewTickets).mockResolvedValue({
    one: ticket('Closed'), two: { ...ticket('unavailable'), unavailable: true, error: 'Ticketing copy unavailable' },
  });
  render(<MeetingTypesModal records={[audit('one', 'MCM', 'Monthly Coaching'), audit('two', 'MCM', 'Monthly Coaching')]} onClose={vi.fn()} />);
  expect(await screen.findByText('0 open · 1 closed · 1 unavailable Quality tickets')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Monthly Coaching/ }));
  const table = screen.getByRole('region', { name: 'Completed quality audits table' });
  expect(table).toHaveTextContent('Ticket unavailable');
  expect(table).toHaveTextContent('KBC-000001');
});

it('keeps a ticket visible after its audit was saved back to draft and flags cleared concerns', async () => {
  vi.mocked(qualityReviewTickets).mockResolvedValue({
    draft: { ...ticket('Open'), reviewStatus: 'draft', redCleared: true, concernCleared: true },
  });
  render(<MeetingTypesModal records={[{ ...audit('draft', 'MCM', 'Monthly Coaching'), reviewStatus: 'draft' }]} onClose={vi.fn()} />);
  expect(await screen.findByText('1 open · 0 closed Quality ticket')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Monthly Coaching/ })).toHaveTextContent('0 audits');
  fireEvent.click(screen.getByRole('button', { name: /Monthly Coaching/ }));
  const table = screen.getByRole('region', { name: 'Completed quality audits table' });
  expect(table).toHaveTextContent('Audit saved as a draft');
  expect(table).toHaveTextContent('Audit no longer has a Red or Amber rating');
});
