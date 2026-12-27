import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { feedbackApi, type FeedbackQualityTicket } from '@/api/feedback';
import FeedbackStatusCell from './FeedbackStatusCell';

vi.mock('@/api/feedback', () => ({ feedbackApi: { qualityTicketDetail: vi.fn(), updateQualityTicket: vi.fn() } }));
const ticket: FeedbackQualityTicket = {
  id: 'ticket-12', publicId: 'KBC-12', status: 'Open', assignedTo: 'Synthetic reviewer', assignedAccountId: 8,
  notesCount: 2, lastUpdate: '2026-12-01T09:00:00Z', version: 'a'.repeat(64), syncPending: false,
};
const saved = vi.fn();
const show = (value = ticket) => render(<FeedbackStatusCell responseId={12} ticket={value} onSaved={saved} />);
const trigger = () => screen.getByRole('button', { name: 'Change ticket status for feedback response 12' });
async function open() {
  fireEvent.click(trigger());
  return screen.findByRole('button', { name: 'Closed' });
}
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValue({ ticket: { ...ticket, version: 'b'.repeat(64) }, assignees: [] });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe('Feedback table status popover', () => {
  it('opens a portalled menu and saves with the freshly loaded server version', async () => {
    const updated = { ...ticket, status: 'Closed' };
    vi.mocked(feedbackApi.updateQualityTicket).mockResolvedValue({ ticket: updated });
    const { container } = show();
    expect(feedbackApi.qualityTicketDetail).not.toHaveBeenCalled();
    fireEvent.click(await open());
    await waitFor(() => expect(saved).toHaveBeenCalledWith(updated));
    expect(feedbackApi.updateQualityTicket).toHaveBeenCalledWith(12, expect.objectContaining({
      action: 'status', status: 'Closed', expectedVersion: 'b'.repeat(64), requestId: expect.any(String),
    }));
    expect(container.querySelector('[role="dialog"]')).toBeNull();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trigger()).toHaveFocus();
  });

  it('offers Pending and reopens a closed ticket directly', async () => {
    show({ ...ticket, status: 'Closed' });
    vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValue({ ticket: { ...ticket, status: 'Closed' }, assignees: [] });
    vi.mocked(feedbackApi.updateQualityTicket).mockResolvedValue({ ticket: { ...ticket, status: 'Pending' } });
    await open();
    expect(screen.getByRole('button', { name: 'Closed' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Pending' }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(expect.objectContaining({ status: 'Pending' })));
    expect(feedbackApi.updateQualityTicket).toHaveBeenCalledWith(12, expect.objectContaining({ action: 'status', status: 'Pending' }));
  });

  it('keeps a failed change visible and reuses its request ID when retried', async () => {
    vi.mocked(feedbackApi.updateQualityTicket).mockRejectedValueOnce(new Error('Network timeout'))
      .mockResolvedValueOnce({ ticket: { ...ticket, status: 'Closed' } });
    show();
    fireEvent.click(await open());
    expect(await screen.findByRole('alert')).toHaveTextContent('Network timeout');
    expect(saved).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Closed' }));
    await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
    const calls = vi.mocked(feedbackApi.updateQualityTicket).mock.calls;
    expect(calls[0][1].requestId).toBe(calls[1][1].requestId);
  });

  it('blocks duplicate clicks and dismissal while a save is in flight', async () => {
    let finish!: (value: { ticket: FeedbackQualityTicket }) => void;
    vi.mocked(feedbackApi.updateQualityTicket).mockReturnValue(new Promise(resolve => { finish = resolve; }));
    show();
    const close = await open();
    fireEvent.click(close); fireEvent.click(close);
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(feedbackApi.updateQualityTicket).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await act(async () => { finish({ ticket: { ...ticket, status: 'Closed' } }); });
  });

  it('does not change a ticket without a saved selection and restores focus on Escape', async () => {
    show();
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Open' }));
    expect(feedbackApi.updateQualityTicket).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trigger()).toHaveFocus();
  });

  it('disables status updates while creation/synchronization is pending or the copy is unavailable', () => {
    const { rerender } = show({ ...ticket, syncPending: true });
    expect(trigger()).toBeDisabled();
    rerender(<FeedbackStatusCell responseId={12} ticket={{ ...ticket, unavailable: true }} onSaved={saved} />);
    expect(trigger()).toBeDisabled();
    expect(feedbackApi.qualityTicketDetail).not.toHaveBeenCalled();
  });

  it('refuses a changed ticket identity and allows retry after a detail load failure', async () => {
    vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValueOnce({ ticket: { ...ticket, id: 'other-ticket' }, assignees: [] })
      .mockResolvedValueOnce({ ticket, assignees: [] });
    show(); fireEvent.click(trigger());
    expect(await screen.findByRole('alert')).toHaveTextContent('The linked ticket changed');
    expect(screen.queryByRole('button', { name: 'Closed' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh ticket' }));
    expect(await screen.findByRole('button', { name: 'Closed' })).toBeEnabled();
    expect(feedbackApi.updateQualityTicket).not.toHaveBeenCalled();
  });
});
