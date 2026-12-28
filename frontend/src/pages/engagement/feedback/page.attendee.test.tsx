import type { ReactNode } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { feedbackApi, type FeedbackForm, type FeedbackRecipient, type FeedbackResponse } from '@/api/feedback';
import { buildFeedbackResponsePdf } from '@/features/feedback/feedbackResponsePdf';
import FeedbackPage from './page';

vi.mock('@/api/feedback', () => ({ feedbackApi: {
  listForms: vi.fn(), responses: vi.fn(), response: vi.fn(), analytics: vi.fn(), recipients: vi.fn(),
  attendees: vi.fn(), attendeeEmail: vi.fn(), importAttendees: vi.fn(), retryAttendeeInvitations: vi.fn(),
} }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock('@/hooks/useOperatorIdentity', () => ({ useOperatorIdentity: () => ({ name: 'Synthetic reviewer', role: 'staff' }) }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.resetAllMocks(); });

function response(overrides: Partial<FeedbackResponse> = {}): FeedbackResponse {
  return {
    id: 1, formId: 5, formTitle: 'Workshop feedback', templateKey: 'workshop',
    formType: 'attendee_feedback', learnerId: '', learnerName: 'Example guest', programme: '',
    deliveryId: null, sessionTitle: '', sessionStartsAt: null, tutorName: '',
    status: 'completed', startedAt: '2026-11-30T12:00:00Z', updatedAt: '2026-11-30T12:01:00Z',
    submittedAt: '2026-11-30T12:01:00Z', sections: [], ...overrides,
  };
}

function setupAssigned(formType: FeedbackForm['formType'] = 'attendee_feedback') {
  const form = {
    id: 5, title: 'Workshop feedback', formType, status: 'published', assignedCount: 2,
    responseCount: 1, createdAt: '2026-11-30T12:00:00Z', updatedAt: '2026-11-30T12:00:00Z',
  } as FeedbackForm;
  const recipient = {
    key: 'attendee-1', learnerId: '', learnerName: 'Example guest', email: 'guest@example.test',
    programme: '', sourceType: 'event', sourceLabel: 'Imported attendees', sourceTitle: form.title,
    sourceSubtitle: 'Partner', assignedAt: '2026-11-30T12:00:00Z', responseStatus: 'completed', recipientType: 'guest',
  } as FeedbackRecipient;
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [form], summary: { totalForms: 1, publishedForms: 1, draftForms: 0, totalResponses: 1 } });
  vi.mocked(feedbackApi.analytics).mockResolvedValue({ analytics: null as never });
  vi.mocked(feedbackApi.recipients).mockResolvedValue({ recipients: [recipient], sources: [], lectures: [], total: 1, page: 1, pageSize: 50 });
  vi.mocked(feedbackApi.attendees).mockResolvedValue({ recipients: [] });
  vi.mocked(feedbackApi.attendeeEmail).mockResolvedValue({ setting: { subject: 'Invitation', body: 'Welcome' }, templates: [], sender: 'events@example.test', replyTo: 'events@example.test' });
  render(<MemoryRouter><FeedbackPage /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: 'Forms' }));
}

it('opens a read-only attendee list from Assigned and keeps email editing and upload in Import attendees', async () => {
  setupAssigned();
  fireEvent.click(await screen.findByRole('button', { name: 'View list of assignments for Workshop feedback (2)' }));
  const assigned = await screen.findByRole('dialog');
  expect(within(assigned).getByRole('heading', { name: 'Assigned attendees — Workshop feedback' })).toBeInTheDocument();
  expect(await within(assigned).findByText('Example guest')).toBeInTheDocument();
  expect(within(assigned).getByRole('columnheader', { name: 'Attendee' })).toBeInTheDocument();
  expect(within(assigned).getByText('Guest', { exact: true })).toBeInTheDocument();
  expect(within(assigned).getByText('Completed')).toBeInTheDocument();
  expect(within(assigned).queryByText('Invitation email')).not.toBeInTheDocument();
  expect(within(assigned).queryByLabelText('Attendance spreadsheet')).not.toBeInTheDocument();
  expect(feedbackApi.recipients).toHaveBeenCalledWith(5, '', 1, 50, undefined);
  expect(feedbackApi.attendees).not.toHaveBeenCalled();
  expect(feedbackApi.attendeeEmail).not.toHaveBeenCalled();
  fireEvent.click(within(assigned).getByRole('button', { name: 'Back' }));
  fireEvent.click(screen.getByRole('button', { name: 'Import attendees' }));
  const importing = await screen.findByRole('dialog');
  expect(await within(importing).findByText('Invitation email')).toBeInTheDocument();
  expect(within(importing).getByLabelText('Attendance spreadsheet')).toBeInTheDocument();
  expect(feedbackApi.attendees).toHaveBeenCalledWith(5);
  expect(feedbackApi.attendeeEmail).toHaveBeenCalledWith(5);
  expect(feedbackApi.importAttendees).not.toHaveBeenCalled();
  expect(feedbackApi.retryAttendeeInvitations).not.toHaveBeenCalled();
});

it.each([
  ['general', 'Assigned learners — Workshop feedback', 'Learner'],
  ['post_event', 'Assigned attendees — Workshop feedback', 'Attendee'],
] as const)('preserves the Assigned list for %s forms', async (formType, title, column) => {
  setupAssigned(formType);
  fireEvent.click(await screen.findByRole('button', { name: 'View list of assignments for Workshop feedback (2)' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByRole('heading', { name: title })).toBeInTheDocument();
  expect(await within(dialog).findByText('Example guest')).toBeInTheDocument();
  expect(within(dialog).getByRole('columnheader', { name: column })).toBeInTheDocument();
});

it('labels guest and learner responses separately in the table and response details', async () => {
  const guest = response();
  const learner = response({ id: 2, learnerId: '11', learnerName: 'Example learner' });
  const employer = response({ id: 3, formType: 'post_progress_review_employer', learnerId: '11', learnerName: 'Example employer' });
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [], summary: { totalForms: 0, publishedForms: 0, draftForms: 0, totalResponses: 3 } });
  vi.mocked(feedbackApi.responses).mockResolvedValue({ responses: [guest, learner, employer] });
  vi.mocked(feedbackApi.analytics).mockResolvedValue({ analytics: {} as never });
  vi.mocked(feedbackApi.response).mockResolvedValue({ response: guest });
  render(<MemoryRouter><FeedbackPage /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: 'Responses' }));
  const table = await screen.findByRole('table', { name: 'Feedback responses' });
  const guestRow = within(table).getByText('Example guest').closest('tr')!;
  expect(within(guestRow).getByText('Guest')).toBeInTheDocument();
  expect(within(guestRow).queryByText('Learner')).not.toBeInTheDocument();
  expect(within(within(table).getByText('Example learner').closest('tr')!).getByText('Learner')).toBeInTheDocument();
  expect(within(within(table).getByText('Example employer').closest('tr')!).getByText('Employer')).toBeInTheDocument();
  fireEvent.click(within(guestRow).getByRole('button', { name: guest.formTitle }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('Guest')).toBeInTheDocument();
  expect(within(dialog).queryByText('Learner')).not.toBeInTheDocument();
});

it.each([
  ['attendee_feedback', '', 'Guest'],
  ['attendee_feedback', '11', 'Learner'],
  ['attendee_feedback', null, 'Attendee'],
  ['post_event', '', 'Guest'],
  ['event_rsvp', '', 'Guest'],
  ['general', null, 'Learner'],
  ['post_progress_review_employer', '11', 'Employer'],
] as const)('uses the same respondent label in the PDF for %s / %s', async (formType, learnerId, label) => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue({ ok: false } as Response);
  const doc = await buildFeedbackResponsePdf(response({ formType, learnerId }));
  const output = doc.output();
  expect(output).toContain(`(${label}) Tj`);
  if (label === 'Guest') expect(output).not.toContain('(Learner) Tj');
});
