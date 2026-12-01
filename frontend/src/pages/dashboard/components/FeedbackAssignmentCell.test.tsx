import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { feedbackApi, type FeedbackQualityTicket } from '@/api/feedback';
import { qualityReviewTicketDetail, updateQualityReviewTicket } from '@/api/coachingQualityReviews';
import FeedbackAssignmentCell from './FeedbackAssignmentCell';

vi.mock('@/api/feedback', () => ({ feedbackApi: { qualityTicketDetail: vi.fn(), updateQualityTicket: vi.fn() } }));
vi.mock('@/api/coachingQualityReviews', () => ({ qualityReviewTicketDetail: vi.fn(), updateQualityReviewTicket: vi.fn() }));
const ticket: FeedbackQualityTicket = {
  id: 'ticket-12', publicId: 'KBC-12', status: 'Open', assignedTo: 'Original Reviewer', assignedAccountId: 8,
  notesCount: 2, lastUpdate: '2026-11-29T09:00:00Z', version: 'a'.repeat(64), syncPending: false,
};
const people = [{ id: 8, name: 'Original Reviewer' }, { id: 9, name: 'Other Reviewer' }];
const saved = vi.fn();
function show(value: FeedbackQualityTicket | undefined = ticket) {
  return render(<FeedbackAssignmentCell responseId={12} ticket={value} available onSaved={saved} />);
}
async function open() {
  fireEvent.click(screen.getByRole('button', { name: 'Change assignment for feedback response 12' }));
  return screen.findByLabelText('Assigned staff member');
}
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValue({ ticket, assignees: people });
  vi.mocked(qualityReviewTicketDetail).mockResolvedValue({ ticket, assignees: people });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('Table assignment editor', () => {
  it('loads staff on click, then saves the selected account using the current server version', async () => {
    const updated = { ...ticket, assignedTo: 'Other Reviewer', assignedAccountId: 9 };
    vi.mocked(feedbackApi.updateQualityTicket).mockResolvedValue({ ticket: updated });
    show(); expect(feedbackApi.qualityTicketDetail).not.toHaveBeenCalled();
    const select = await open();
    expect(select).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Save assignment' })).toBeDisabled();
    fireEvent.change(select, { target: { value: '9' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save assignment' }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(updated));
    expect(feedbackApi.updateQualityTicket).toHaveBeenCalledWith(12, expect.objectContaining({
      action: 'assign', accountId: 9, expectedVersion: ticket.version, requestId: expect.any(String),
    }));
  });

  it('supports removing an assignment', async () => {
    vi.mocked(feedbackApi.updateQualityTicket).mockResolvedValue({ ticket: { ...ticket, assignedTo: '', assignedAccountId: null } });
    show(); fireEvent.change(await open(), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save assignment' }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(feedbackApi.updateQualityTicket).toHaveBeenCalledWith(12, expect.objectContaining({ action: 'assign', accountId: null }));
  });

  it('preserves the selected staff and request ID when retrying a failed save', async () => {
    vi.mocked(feedbackApi.updateQualityTicket).mockRejectedValue(new Error('Synthetic network timeout'));
    show(); const select = await open();
    fireEvent.change(select, { target: { value: '9' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save assignment' }));
    await screen.findByText('Synthetic network timeout');
    expect(select).toHaveValue('9');
    fireEvent.click(screen.getByRole('button', { name: 'Save assignment' }));
    await waitFor(() => expect(feedbackApi.updateQualityTicket).toHaveBeenCalledTimes(2));
    const calls = vi.mocked(feedbackApi.updateQualityTicket).mock.calls;
    expect(calls[0][1].requestId).toBe(calls[1][1].requestId);
    expect(saved).not.toHaveBeenCalled();
  });

  it('refreshes after a conflict without discarding the selection', async () => {
    vi.mocked(feedbackApi.updateQualityTicket).mockRejectedValue(new Error('Ticket changed. Refresh before saving.'));
    show(); fireEvent.change(await open(), { target: { value: '9' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save assignment' }));
    await screen.findByText('Ticket changed. Refresh before saving.');
    vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValue({ ticket: { ...ticket, version: 'b'.repeat(64) }, assignees: people });
    vi.mocked(feedbackApi.updateQualityTicket).mockResolvedValue({ ticket: { ...ticket, assignedTo: 'Other Reviewer', assignedAccountId: 9 } });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh options' }));
    expect(await screen.findByLabelText('Assigned staff member')).toHaveValue('9');
    fireEvent.click(screen.getByRole('button', { name: 'Save assignment' }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(feedbackApi.updateQualityTicket).toHaveBeenLastCalledWith(12, expect.objectContaining({ expectedVersion: 'b'.repeat(64), accountId: 9 }));
  });

  it('cancels with Escape and returns keyboard focus without saving', async () => {
    show(); const select = await open();
    fireEvent.change(select, { target: { value: '9' } });
    fireEvent.keyDown(select, { key: 'Escape' });
    expect(screen.getByRole('button', { name: 'Change assignment for feedback response 12' })).toHaveFocus();
    expect(feedbackApi.updateQualityTicket).not.toHaveBeenCalled();
  });

  it('blocks rows without a ticket or with pending synchronization', () => {
    const result = render(<FeedbackAssignmentCell responseId={12} available onSaved={saved} />);
    expect(screen.getByRole('button', { name: 'Change assignment for feedback response 12' })).toBeDisabled();
    result.rerender(<FeedbackAssignmentCell responseId={12} ticket={{ ...ticket, syncPending: true }} available onSaved={saved} />);
    expect(screen.getByRole('button', { name: 'Change assignment for feedback response 12' })).toBeDisabled();
    expect(feedbackApi.qualityTicketDetail).not.toHaveBeenCalled();
  });

  it('does not submit twice or dismiss while a save is in flight', async () => {
    let finish!: (value: { ticket: FeedbackQualityTicket }) => void;
    vi.mocked(feedbackApi.updateQualityTicket).mockReturnValue(new Promise(resolve => { finish = resolve; }));
    show(); const select = await open(); fireEvent.change(select, { target: { value: '9' } });
    const form = screen.getByRole('form', { name: 'Assign feedback response 12' });
    fireEvent.submit(form); fireEvent.submit(form); fireEvent.keyDown(form, { key: 'Escape' });
    expect(feedbackApi.updateQualityTicket).toHaveBeenCalledTimes(1);
    expect(form).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    await act(async () => finish({ ticket: { ...ticket, assignedAccountId: 9, assignedTo: 'Other Reviewer' } }));
  });

  it('assigns an existing Quality audit ticket from the same editor', async () => {
    const updated = { ...ticket, assignedTo: 'Other Reviewer', assignedAccountId: 9 };
    vi.mocked(updateQualityReviewTicket).mockResolvedValue({ ticket: updated });
    render(<FeedbackAssignmentCell reviewId="synthetic-audit" ticket={ticket} available onSaved={saved} />);
    fireEvent.click(screen.getByRole('button', { name: 'Change assignment for quality audit synthetic-audit' }));
    fireEvent.change(await screen.findByLabelText('Assigned staff member'), { target: { value: '9' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save assignment' }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(updated));
    expect(qualityReviewTicketDetail).toHaveBeenCalledWith('synthetic-audit');
    expect(updateQualityReviewTicket).toHaveBeenCalledWith('synthetic-audit', expect.objectContaining({
      action: 'assign', accountId: 9, expectedVersion: ticket.version,
    }));
    expect(feedbackApi.updateQualityTicket).not.toHaveBeenCalled();
  });
});
