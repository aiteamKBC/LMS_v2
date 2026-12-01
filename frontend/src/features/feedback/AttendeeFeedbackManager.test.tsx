import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { feedbackApi, type FeedbackForm } from '@/api/feedback';
import { AttendeeFeedbackManager } from './AttendeeFeedbackManager';

vi.mock('@/api/feedback', () => ({ feedbackApi: {
  attendees: vi.fn(), importAttendees: vi.fn(), retryAttendeeInvitations: vi.fn(),
  attendeeEmail: vi.fn(), previewAttendeeEmail: vi.fn(), saveAttendeeEmail: vi.fn(),
} }));
const form = { id: 1, title: 'Workshop feedback', status: 'published', formType: 'attendee_feedback' } as FeedbackForm;
const preview = {
  attendeeCount: 2, learnerCount: 1, guestCount: 1, errors: [], attendeePreviewTruncated: false,
  attendees: [{ row: 2, name: 'Learner', email: 'learner@example.test', organization: '', learnerId: '11' },
    { row: 3, name: 'Guest', email: 'guest@example.test', organization: 'Partner', learnerId: null }],
};

afterEach(cleanup);
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(feedbackApi.attendees).mockResolvedValue({ recipients: [] });
  vi.mocked(feedbackApi.attendeeEmail).mockResolvedValue({ setting: { subject: 'Invitation', body: 'Welcome' }, templates: [], sender: 'events@example.test', replyTo: 'events@example.test' });
  vi.mocked(feedbackApi.importAttendees).mockResolvedValue({ preview });
});

async function openAndPreview() {
  const user = userEvent.setup();
  const onClose = vi.fn(), onChanged = vi.fn();
  render(<AttendeeFeedbackManager form={form} onClose={onClose} onChanged={onChanged} />);
  await screen.findByText('No attendees imported yet.');
  const file = new File(['Name,Email\nGuest,guest@example.test'], 'attendees.csv', { type: 'text/csv' });
  await user.upload(screen.getByLabelText('Attendance spreadsheet'), file);
  await user.click(screen.getByRole('button', { name: 'Preview spreadsheet' }));
  await screen.findByRole('region', { name: 'Spreadsheet preview' });
  return { user, file, onClose, onChanged };
}

describe('Online Event Feedback import', () => {
  it('previews routing and optional organization before any distribution', async () => {
    const { file } = await openAndPreview();
    expect(feedbackApi.importAttendees).toHaveBeenCalledExactlyOnceWith(1, file);
    expect(feedbackApi.retryAttendeeInvitations).not.toHaveBeenCalled();
    expect(screen.getByText('LMS')).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Email' })).toBeInTheDocument();
    expect(screen.getByText('Partner')).toBeInTheDocument();
  });

  it('blocks import when spreadsheet rows have errors', async () => {
    vi.mocked(feedbackApi.importAttendees).mockResolvedValue({ preview: { ...preview, errors: [{ row: 3, error: 'email is duplicated' }] } });
    await openAndPreview();
    expect(screen.getByRole('alert')).toHaveTextContent('Row 3: email is duplicated');
    expect(screen.getByRole('button', { name: 'Import and distribute feedback' })).toBeDisabled();
  });

  it('clears the preview when a different file is selected', async () => {
    const { user } = await openAndPreview();
    await user.upload(screen.getByLabelText('Attendance spreadsheet'), new File(['Name,Email'], 'different.csv', { type: 'text/csv' }));
    expect(screen.queryByRole('button', { name: 'Import and distribute feedback' })).not.toBeInTheDocument();
  });

  it('imports and drains pending batches while leaving failures visible', async () => {
    const { user, file, onChanged } = await openAndPreview();
    vi.mocked(feedbackApi.importAttendees).mockResolvedValue({ preview, added: 2, sent: 1, failed: 1, pending: 1, remaining: 2 });
    vi.mocked(feedbackApi.retryAttendeeInvitations).mockResolvedValue({ sent: 1, failed: 0, pending: 0, remaining: 1 });
    await user.click(screen.getByRole('button', { name: 'Import and distribute feedback' }));
    await screen.findByText(/2 guest invitation\(s\) sent; 1 failed/);
    expect(feedbackApi.importAttendees).toHaveBeenLastCalledWith(1, file, false);
    expect(feedbackApi.retryAttendeeInvitations).toHaveBeenCalledExactlyOnceWith(1, true);
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it('reports partial failure and permits retry without reimporting the file', async () => {
    const { user } = await openAndPreview();
    vi.mocked(feedbackApi.importAttendees).mockRejectedValue(new Error('Network interrupted'));
    vi.mocked(feedbackApi.attendees).mockResolvedValue({ recipients: [{ id: 5, name: 'Guest', email: 'guest@example.test', organization: '', learnerId: null, inviteStatus: 'pending', error: '' }] });
    await user.click(screen.getByRole('button', { name: 'Import and distribute feedback' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Imported attendees and any successful invitations are retained');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Send pending / retry failed' })).toBeEnabled());
    vi.mocked(feedbackApi.retryAttendeeInvitations).mockResolvedValue({ sent: 1, failed: 0, pending: 0, remaining: 0 });
    await user.click(screen.getByRole('button', { name: 'Send pending / retry failed' }));
    await screen.findByText(/1 guest invitation\(s\) sent/);
    expect(feedbackApi.retryAttendeeInvitations).toHaveBeenCalledExactlyOnceWith(1);
  });

  it('requires a published form and supports keyboard close', async () => {
    const onClose = vi.fn();
    render(<AttendeeFeedbackManager form={{ ...form, status: 'draft' }} onClose={onClose} onChanged={vi.fn()} />);
    expect(screen.getByLabelText('Attendance spreadsheet')).toBeDisabled();
    expect(screen.getByText(/Publish this form before/)).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('blocks distribution and protects closing when invitation edits are unsaved', async () => {
    const { user, onClose } = await openAndPreview();
    await user.type(screen.getByLabelText('Message'), ' Changed');
    expect(screen.getByRole('button', { name: 'Import and distribute feedback' })).toBeDisabled();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).not.toHaveBeenCalled();
    confirm.mockReturnValue(true);
    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalledOnce(); confirm.mockRestore();
  });
});
