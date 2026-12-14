import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { feedbackApi } from '@/api/feedback';
import { AttendeeEmailEditor } from './AttendeeEmailEditor';

vi.mock('@/api/feedback', () => ({ feedbackApi: { attendeeEmail: vi.fn(), previewAttendeeEmail: vi.fn(), saveAttendeeEmail: vi.fn() } }));
const setting = { subject: 'Feedback: {{form_title}}', body: 'Hello {{recipient_name}},\nPlease share your feedback.' };
const context = { setting, templates: [{ key: 'default', name: 'Default invitation', ...setting },
  { key: 'brief', name: 'Short invitation', subject: 'Quick feedback', body: 'Your opinion matters.' }],
sender: 'events@example.test', replyTo: 'events@example.test' };
afterEach(cleanup);
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(feedbackApi.attendeeEmail).mockResolvedValue(context);
  vi.mocked(feedbackApi.previewAttendeeEmail).mockResolvedValue({ subject: 'Preview subject', html: '<p>Branded preview</p>' });
});
async function open() {
  const user = userEvent.setup(), ready = vi.fn(), dirty = vi.fn(), busy = vi.fn();
  render(<AttendeeEmailEditor formId={5} disabled={false} onReadyChange={ready} onDirtyChange={dirty} onBusyChange={busy} />);
  await screen.findByRole('textbox', { name: 'Subject' });
  // The contenteditable fields paint their saved values in effects after mount.
  await waitFor(() => {
    expect(screen.getByRole('textbox', { name: 'Subject' })).not.toBeEmptyDOMElement();
    expect(screen.getByRole('textbox', { name: 'Message' })).not.toBeEmptyDOMElement();
  });
  return { user, ready, dirty, busy };
}

it('loads the saved per-form subject and message with fixed sender information', async () => {
  const { ready } = await open();
  expect(feedbackApi.attendeeEmail).toHaveBeenCalledExactlyOnceWith(5);
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toHaveTextContent('Hello Recipient name, Please share your feedback.'));
  expect(screen.getByLabelText('Message template')).toHaveValue('default');
  expect(ready).toHaveBeenLastCalledWith(true);
});

it('previews edited copy with the server renderer then saves only that form', async () => {
  const { user, ready, dirty } = await open();
  await user.clear(screen.getByLabelText('Message')); await user.type(screen.getByLabelText('Message'), 'A custom invitation');
  expect(ready).toHaveBeenLastCalledWith(false); expect(dirty).toHaveBeenLastCalledWith(true);
  expect(screen.queryByRole('button', { name: 'Save email for this form' })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Preview email' }));
  const frame = await screen.findByTitle('Invitation email preview');
  // The form opens normally in a separate tab; scripts and same-origin access
  // remain disabled inside the email preview itself.
  expect(frame).toHaveAttribute('sandbox', 'allow-popups allow-popups-to-escape-sandbox');
  expect(frame.getAttribute('sandbox')).not.toContain('allow-scripts');
  expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin');
  expect(screen.getByText(/feedback button opens a read-only form preview in a new tab/)).toBeInTheDocument();
  expect(screen.getByTitle('Invitation email preview')).toHaveAttribute('srcdoc', '<p>Branded preview</p>');
  expect(feedbackApi.previewAttendeeEmail).toHaveBeenCalledWith(5, { ...setting, body: 'A custom invitation' });
  vi.mocked(feedbackApi.saveAttendeeEmail).mockResolvedValue({ setting: { ...setting, body: 'A custom invitation' } });
  await user.click(screen.getByRole('button', { name: 'Save email for this form' }));
  await screen.findByText('Email saved for this form. Sending and retries will use this message.');
  expect(feedbackApi.saveAttendeeEmail).toHaveBeenCalledWith(5, { ...setting, body: 'A custom invitation' });
  expect(ready).toHaveBeenLastCalledWith(true); expect(dirty).toHaveBeenLastCalledWith(false);
});

it('invalidates the previous preview whenever the draft changes', async () => {
  const { user } = await open();
  await user.click(screen.getByRole('button', { name: 'Preview email' }));
  await screen.findByTitle('Invitation email preview');
  await user.type(screen.getByLabelText('Subject'), ' Updated');
  expect(screen.queryByTitle('Invitation email preview')).not.toBeInTheDocument();
  expect(feedbackApi.saveAttendeeEmail).not.toHaveBeenCalled();
});

it('applies a preset while allowing a custom message without clearing the draft', async () => {
  const { user } = await open();
  await user.selectOptions(screen.getByLabelText('Message template'), 'brief');
  expect(screen.getByRole('textbox', { name: 'Subject' })).toHaveTextContent('Quick feedback');
  await user.selectOptions(screen.getByLabelText('Message template'), '');
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveTextContent('Your opinion matters.');
});

it('preserves unsaved edits and keeps distribution blocked after a save failure', async () => {
  const { user, ready } = await open();
  await user.clear(screen.getByLabelText('Message')); await user.type(screen.getByLabelText('Message'), 'Updated invitation');
  await user.click(screen.getByRole('button', { name: 'Preview email' }));
  await screen.findByTitle('Invitation email preview');
  vi.mocked(feedbackApi.saveAttendeeEmail).mockRejectedValue(new Error('Save unavailable'));
  await user.click(screen.getByRole('button', { name: 'Save email for this form' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Save unavailable');
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveTextContent('Updated invitation');
  expect(ready).toHaveBeenLastCalledWith(false);
  await user.click(screen.getByRole('button', { name: 'Discard email changes' }));
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toHaveTextContent('Hello Recipient name, Please share your feedback.'));
  expect(ready).toHaveBeenLastCalledWith(true);
});

it('blocks distribution while settings cannot load and supports reload', async () => {
  vi.mocked(feedbackApi.attendeeEmail).mockRejectedValueOnce(new Error('Settings unavailable'));
  const { ready } = (() => {
    const ready = vi.fn();
    render(<AttendeeEmailEditor formId={5} disabled={false} onReadyChange={ready} onDirtyChange={vi.fn()} onBusyChange={vi.fn()} />);
    return { ready };
  })();
  expect(await screen.findByRole('alert')).toHaveTextContent('Settings unavailable');
  expect(ready).toHaveBeenLastCalledWith(false);
  await userEvent.click(screen.getByRole('button', { name: 'Reload email settings' }));
  await screen.findByRole('textbox', { name: 'Subject' });
  await waitFor(() => expect(ready).toHaveBeenLastCalledWith(true));
});

it('blocks preview and distribution for an older saved broken field while allowing repair', async () => {
  vi.mocked(feedbackApi.attendeeEmail).mockResolvedValue({ ...context, setting: { subject: 'Invitation', body: 'Hi {{recipient_name}' } });
  const { user, ready } = await open();
  expect(screen.getByRole('alert')).toHaveTextContent('personalised field is incomplete');
  expect(screen.getByRole('button', { name: 'Preview email' })).toBeDisabled();
  expect(ready).toHaveBeenLastCalledWith(false);
  expect(feedbackApi.previewAttendeeEmail).not.toHaveBeenCalled();
  await user.clear(screen.getByRole('textbox', { name: 'Message' }));
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Hello');
  expect(screen.getByRole('button', { name: 'Preview email' })).toBeEnabled();
});
