import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { FeedbackQualityTicket } from '@/api/feedback';
import { qualityReviewTicketDetail, uploadQualityReviewTicketFile } from '@/api/coachingQualityReviews';
import FeedbackTicketPanel from './FeedbackTicketPanel';

vi.mock('@/api/feedback', () => ({ feedbackApi: { qualityTicketDetail: vi.fn(), updateQualityTicket: vi.fn() } }));
vi.mock('@/api/coachingQualityReviews', () => ({ qualityReviewTicketDetail: vi.fn(), updateQualityReviewTicket: vi.fn(),
  uploadQualityReviewTicketFile: vi.fn(), qualityEvidenceFileUrl: (review: string, id: string) => `/files/${review}/${id}` }));

const ticket: FeedbackQualityTicket = {
  id: 'ticket-1', publicId: 'KBC-1', status: 'Open', assignedTo: '', assignedAccountId: null,
  notesCount: 0, lastUpdate: '2026-12-03T09:00:00Z', version: 'a'.repeat(64), syncPending: false, notes: [],
};
const show = () => render(<FeedbackTicketPanel reviewId="15de97c8-22e0-4227-ad29-5e69fec1ecf5"
  onSaved={vi.fn()} onDirtyChange={vi.fn()} onBusyChange={vi.fn()} />);

beforeEach(() => { vi.clearAllMocks(); vi.useFakeTimers({ shouldAdvanceTime: true }); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe('FeedbackTicketPanel loading', () => {
  it('retries a dropped connection automatically and then shows the ticket', async () => {
    vi.mocked(qualityReviewTicketDetail)
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce({ ticket, assignees: [] } as never);
    show();
    expect(await screen.findByText(/connection to the LMS was interrupted\. Retrying automatically/)).toBeInTheDocument();
    expect(screen.queryByText(/Failed to fetch/)).not.toBeInTheDocument();
    expect(screen.queryByText(/unsaved note/)).not.toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(2000);
    expect(await screen.findByText('Quality ticket KBC-1')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(qualityReviewTicketDetail).toHaveBeenCalledTimes(2);
  });

  it('stops retrying after three attempts and asks for a manual refresh', async () => {
    vi.mocked(qualityReviewTicketDetail).mockRejectedValue(new TypeError('Failed to fetch'));
    show();
    for (const [index, delay] of [2000, 5000, 10000].entries()) {
      await vi.waitFor(() => expect(qualityReviewTicketDetail).toHaveBeenCalledTimes(index + 1));
      await screen.findByText(/Retrying automatically/);
      await vi.advanceTimersByTimeAsync(delay);
    }
    expect(await screen.findByText(/Use Refresh ticket to try again/)).toBeInTheDocument();
    expect(qualityReviewTicketDetail).toHaveBeenCalledTimes(4);
    await vi.advanceTimersByTimeAsync(60000);
    expect(qualityReviewTicketDetail).toHaveBeenCalledTimes(4);
  });

  it('does not retry a refusal such as a missing permission', async () => {
    vi.mocked(qualityReviewTicketDetail).mockRejectedValue(Object.assign(new Error('Access required.'), { status: 403 }));
    show();
    expect(await screen.findByText('Access required. Use Refresh ticket to try again.')).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(20000);
    expect(qualityReviewTicketDetail).toHaveBeenCalledTimes(1);
  });

  it('keeps the loaded ticket on screen when a background refresh loses the connection', async () => {
    vi.mocked(qualityReviewTicketDetail)
      .mockResolvedValueOnce({ ticket, assignees: [] } as never)
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValue({ ticket, assignees: [] } as never);
    show();
    await screen.findByText('Quality ticket KBC-1');
    await vi.advanceTimersByTimeAsync(30000);
    expect(await screen.findByText(/Retrying automatically/)).toBeInTheDocument();
    expect(screen.getByText('Quality ticket KBC-1')).toBeInTheDocument();
    expect(screen.getByLabelText('Ticket status')).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(2000);
    await vi.waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });
});

describe('FeedbackTicketPanel notes', () => {
  const notes = [
    { id: 'n1', body: 'First note', author: 'Synthetic Staff', createdAt: '2026-12-01T09:00:00Z' },
    { id: 'n2', body: 'Latest note', author: 'Synthetic Staff', createdAt: '2026-12-02T09:00:00Z' },
  ];
  const before = (first: string, second: string) =>
    Boolean(screen.getByText(first).compareDocumentPosition(screen.getByText(second)) & Node.DOCUMENT_POSITION_FOLLOWING);

  it('puts the note box first on an escalated Quality ticket, newest note on top', async () => {
    vi.mocked(qualityReviewTicketDetail).mockResolvedValue({ ticket: { ...ticket, assignedTo: 'Synthetic Manager',
      assignedAccountId: 7, notesCount: 2, notes }, assignees: [{ id: 7, name: 'Synthetic Manager' }] } as never);
    render(<FeedbackTicketPanel reviewId="15de97c8-22e0-4227-ad29-5e69fec1ecf5" notesFirst
      onSaved={vi.fn()} onDirtyChange={vi.fn()} onBusyChange={vi.fn()} />);
    expect(await screen.findByText('Open · Escalated to Synthetic Manager')).toBeInTheDocument();
    const box = screen.getByLabelText('New internal note');
    expect(box.compareDocumentPosition(screen.getByLabelText('Ticket status')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(before('Latest note', 'First note')).toBe(true);
  });

  it('keeps notes below the settings elsewhere, oldest first', async () => {
    vi.mocked(qualityReviewTicketDetail).mockResolvedValue({ ticket: { ...ticket, notesCount: 2, notes }, assignees: [] } as never);
    show();
    await screen.findByText('First note');
    expect(screen.getByLabelText('Ticket status').compareDocumentPosition(screen.getByLabelText('New internal note')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(before('First note', 'Latest note')).toBe(true);
    expect(screen.queryByText(/Escalated to/)).not.toBeInTheDocument();
  });
});

describe('FeedbackTicketPanel attachments and write access', () => {
  const REVIEW = '15de97c8-22e0-4227-ad29-5e69fec1ecf5';
  const showQuality = () => render(<FeedbackTicketPanel reviewId={REVIEW} notesFirst
    onSaved={vi.fn()} onDirtyChange={vi.fn()} onBusyChange={vi.fn()} />);
  const file = { id: 'file-1', filename: 'evidence.pdf', size: 2048, author: 'Synthetic Manager', createdAt: '2026-12-06T09:00:00Z' };

  it('lets the assignee attach a file and lists it with a download link', async () => {
    vi.mocked(qualityReviewTicketDetail).mockResolvedValue({ ticket: { ...ticket, assignedTo: 'Synthetic Manager', assignedAccountId: 7 },
      assignees: [], canWrite: true } as never);
    vi.mocked(uploadQualityReviewTicketFile).mockResolvedValue({ ticket: { ...ticket, assignedTo: 'Synthetic Manager',
      assignedAccountId: 7, files: [file], filesCount: 1 }, canWrite: true } as never);
    showQuality();
    expect(await screen.findByText('No attachments yet.')).toBeInTheDocument();
    const upload = new File(['%PDF-synthetic'], 'evidence.pdf', { type: 'application/pdf' });
    fireEvent.change(screen.getByLabelText('Attach a file to this ticket'), { target: { files: [upload] } });
    expect(await screen.findByRole('link', { name: 'evidence.pdf' })).toHaveAttribute('href', `/files/${REVIEW}/file-1`);
    expect(uploadQualityReviewTicketFile).toHaveBeenCalledWith(REVIEW, upload);
    expect(screen.getByLabelText('New internal note')).toBeInTheDocument();
  });

  it('shows notes and files read-only to staff who are not assigned', async () => {
    vi.mocked(qualityReviewTicketDetail).mockResolvedValue({ ticket: { ...ticket, assignedTo: 'Synthetic Manager', assignedAccountId: 7,
      files: [file], filesCount: 1, notes: [{ id: 'n1', body: 'Called the coach', author: 'Synthetic Manager', createdAt: '2026-12-06T09:00:00Z' }] },
      assignees: [], canWrite: false } as never);
    showQuality();
    expect(await screen.findByText('Only Synthetic Manager (assigned) or an admin can add notes and attachments.')).toBeInTheDocument();
    expect(screen.getByText('Called the coach')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'evidence.pdf' })).toBeInTheDocument();
    expect(screen.queryByLabelText('New internal note')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Attach a file to this ticket')).not.toBeInTheDocument();
  });

  it('asks for an assignee before anyone but an admin can write', async () => {
    vi.mocked(qualityReviewTicketDetail).mockResolvedValue({ ticket, assignees: [], canWrite: false } as never);
    showQuality();
    expect(await screen.findByText(/Assign this ticket first/)).toBeInTheDocument();
  });
});
