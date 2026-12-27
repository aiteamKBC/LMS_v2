import { StrictMode, type ReactNode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import Swal from 'sweetalert2';
import { feedbackApi, type FeedbackForm, type FeedbackRecipient, type FeedbackResponse } from '@/api/feedback';
import { buildFeedbackResponsePdf } from '@/features/feedback/feedbackResponsePdf';
import FeedbackPage from './page';

vi.mock('@/api/feedback', () => ({ feedbackApi: {
  insightsDashboard: vi.fn(), qualityTickets: vi.fn(), listForms: vi.fn(), responses: vi.fn(), response: vi.fn(), qrResponse: vi.fn(), analytics: vi.fn(), recipients: vi.fn(),
  recipientsByCoach: vi.fn(), recipientsByDay: vi.fn(), learners: vi.fn(), assign: vi.fn(),
  satisfaction: vi.fn(), satisfactionDetail: vi.fn(), reviewSatisfaction: vi.fn(),
  attendees: vi.fn(), attendeeEmail: vi.fn(), importAttendees: vi.fn(), retryAttendeeInvitations: vi.fn(),
} }));
vi.mock('@/features/feedback/FeedbackInsightCharts', () => ({ Plot: () => null }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock('@/hooks/useOperatorIdentity', () => ({ useOperatorIdentity: () => ({ name: 'Synthetic reviewer', role: 'staff' }) }));

beforeEach(() => {
  vi.mocked(feedbackApi.recipientsByCoach).mockResolvedValue({
    coaches: [], coachKey: '', learners: [], totalLearners: 0, totalReviews: 0, totalCompleted: 0,
    page: 1, pageSize: 25, pages: 1,
  });
});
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

const assignedListName = (count: number) => `View list of assignments for Workshop feedback (${count})`;

function setupAssigned(formType: FeedbackForm['formType'] = 'attendee_feedback', recipients?: FeedbackRecipient[], initialUrl?: string) {
  const form = {
    id: 5, title: 'Workshop feedback', formType, status: 'published', assignedCount: recipients?.length ?? 2,
    responseCount: recipients?.filter(item => item.responseStatus === 'completed').length ?? 1,
    createdAt: '2026-11-30T12:00:00Z', updatedAt: '2026-11-30T12:00:00Z',
  } as FeedbackForm;
  const recipient = {
    key: 'attendee-1', learnerId: '', learnerName: 'Example guest', email: 'guest@example.test',
    programme: '', sourceType: 'event', sourceLabel: 'Imported attendees', sourceTitle: form.title,
    sourceSubtitle: 'Partner', assignedAt: '2026-11-30T12:00:00Z', responseStatus: 'completed', recipientType: 'guest',
    assignmentEmail: { status: 'pending', sentAt: null },
  } as FeedbackRecipient;
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [form], summary: { totalForms: 1, publishedForms: 1, draftForms: 0, totalResponses: 1 } });
  vi.mocked(feedbackApi.analytics).mockResolvedValue({ analytics: null as never });
  const assigned = recipients ?? [recipient];
  vi.mocked(feedbackApi.recipients).mockResolvedValue({ recipients: assigned, sources: [], lectures: [], total: assigned.length, page: 1, pageSize: 50 });
  vi.mocked(feedbackApi.attendees).mockResolvedValue({ recipients: [] });
  vi.mocked(feedbackApi.attendeeEmail).mockResolvedValue({ setting: { subject: 'Invitation', body: 'Welcome' }, templates: [], sender: 'events@example.test', replyTo: 'events@example.test' });
  render(<MemoryRouter initialEntries={initialUrl ? [initialUrl] : undefined}><FeedbackPage /></MemoryRouter>);
  if (!initialUrl) fireEvent.click(screen.getByRole('button', { name: 'Forms' }));
}

it('lists form-link submissions in Responses and opens their answers from the usual table', async () => {
  const form = { id: 41, title: 'Module feedback', templateKey: 'module-feedback', formType: 'end_module', status: 'published' } as FeedbackForm;
  const assigned = response({ formType: 'end_module', formTitle: 'Assigned module feedback', formId: 41, templateKey: form.templateKey, learnerName: 'Example learner' });
  const publicResponse = { id: 'abc-qr', formId: 40, templateKey: form.templateKey, formType: 'end_module' as const,
    title: 'Module feedback from QR', email: 'reader@example.test', respondentName: 'Example QR Reader', submittedAt: '2026-12-01T09:00:00Z' };
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [form], summary: { totalForms: 1, publishedForms: 1, draftForms: 0, totalResponses: 1 } });
  vi.mocked(feedbackApi.responses).mockResolvedValue({ responses: [assigned], qrResponses: [publicResponse] });
  vi.mocked(feedbackApi.analytics).mockResolvedValue({ analytics: null as never });
  vi.mocked(feedbackApi.qrResponse).mockResolvedValue({ response: { ...publicResponse,
    layout: { title: publicResponse.title, description: '', instructions: '', sections: [{ title: 'Questions', description: '',
      questions: [{ id: 1, type: 'long_text', text: 'What worked?', required: true, helpText: '', config: {} }] }] },
    answers: { 1: 'The examples helped.' },
  } });

  render(<MemoryRouter><FeedbackPage /></MemoryRouter>);
  expect(screen.queryByRole('button', { name: 'QR responses' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /^Responses$/ }));
  const table = await screen.findByRole('table', { name: 'Feedback responses' });
  expect(within(table).getByText('Example learner')).toBeInTheDocument();
  expect(within(table).getByText(publicResponse.respondentName)).toBeInTheDocument();
  expect(within(table).getByText(publicResponse.email)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Filter by form'), { target: { value: String(form.id) } });
  fireEvent.change(screen.getByLabelText('Search respondent'), { target: { value: 'reader@example' } });
  expect(within(table).queryByText('Example learner')).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Search respondent'), { target: { value: 'Example QR Reader' } });
  fireEvent.click(within(table).getByRole('button', { name: publicResponse.title }));
  const details = await screen.findByRole('dialog');
  expect(within(details).getByRole('heading', { name: 'Feedback response' })).toBeInTheDocument();
  expect(within(details).getByText(publicResponse.respondentName)).toBeInTheDocument();
  expect(within(details).getByText(publicResponse.email)).toBeInTheDocument();
  expect(within(details).getByRole('textbox', { name: /What worked/ })).toHaveValue('The examples helped.');
  expect(feedbackApi.qrResponse).toHaveBeenCalledWith(publicResponse.id);
  expect(feedbackApi.response).not.toHaveBeenCalled();
});

it('shows a disabled View list button with a zero count when nobody is assigned', async () => {
  setupAssigned('general', []);
  const button = await screen.findByRole('button', { name: assignedListName(0) });
  expect(button).toBeDisabled();
  expect(button).toHaveTextContent('View list');
  expect(within(button).getByText('0')).toBeVisible();
  fireEvent.click(button);
  expect(feedbackApi.recipients).not.toHaveBeenCalled();
});

it('opens a read-only attendee list from Assigned and keeps email editing and upload in Import attendees', async () => {
  setupAssigned();
  const button = await screen.findByRole('button', { name: assignedListName(2) });
  expect(button).toHaveAttribute('aria-haspopup', 'dialog');
  expect(within(button).getByText('View list')).toBeVisible();
  expect(within(button).getByText('2')).toBeVisible();
  fireEvent.click(button);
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
  ['mid_module', 'Assigned learners — Workshop feedback', 'Learner'],
  ['end_module', 'Assigned learners — Workshop feedback', 'Learner'],
  ['post_epa_review', 'Assigned learners — Workshop feedback', 'Learner'],
  ['post_progress_review_employer', 'Assigned employers — Workshop feedback', 'Line manager'],
  ['attendee_feedback', 'Assigned attendees — Workshop feedback', 'Attendee'],
  ['post_event', 'Assigned attendees — Workshop feedback', 'Attendee'],
  ['event_rsvp', 'Assigned attendees — Workshop feedback', 'Attendee'],
] as const)('shows the email status in the Assigned list for %s forms', async (formType, title, column) => {
  setupAssigned(formType);
  fireEvent.click(await screen.findByRole('button', { name: assignedListName(2) }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByRole('heading', { name: title })).toBeInTheDocument();
  if (formType === 'post_progress_review_employer') fireEvent.click(within(dialog).getByRole('button', { name: 'All assignments' }));
  expect(await within(dialog).findByText('Example guest')).toBeInTheDocument();
  expect(within(dialog).getByRole('columnheader', { name: column })).toBeInTheDocument();
  expect(within(dialog).getByRole('columnheader', { name: 'Email status' })).toBeInTheDocument();
  expect(within(dialog).getByText('Pending', { exact: true })).toBeInTheDocument();
  expect(feedbackApi.recipients).toHaveBeenCalledWith(5, '', 1, 50, formType === 'post_progress_review_employer' ? '' : undefined);
});

it('pairs each manager with their learner, shows link problems and searches across employer reviews', async () => {
  const first: FeedbackRecipient = {
    key: 'review-1', learnerId: '1', learnerName: 'First manager', email: 'manager@example.test',
    relatedLearnerName: 'First learner', programme: 'Design', recipientType: 'employer',
    source: 'completed_review', deliveryId: null, occurrenceKey: '1', sourceType: 'review', sourceKey: 'review:1',
    sourceLabel: 'Completed review', sourceTitle: 'Review 1', sourceSubtitle: 'Progress review · First learner',
    sourceStartsAt: '2026-07-01T22:30:00Z', assignedAt: '2026-07-01T23:30:00Z',
    sessionTitle: 'Review 1', sessionStartsAt: null, moduleName: '', dueDate: null, formVersion: 1,
    responseStatus: 'completed', assignmentEmail: { status: 'sent', sentAt: '2026-07-02T12:00:00Z' },
  };
  const second: FeedbackRecipient = {
    ...first, key: 'review-2', sourceKey: 'review:2', sourceTitle: 'Review 2', sourceSubtitle: 'Progress review · Second learner',
    learnerId: '2', relatedLearnerName: 'Second learner', learnerName: 'Second manager', email: '',
    responseStatus: 'pending_link', pendingReason: 'missing_employer_account', assignmentEmail: { status: 'not_sent', sentAt: null },
  };
  const rows = [first, second];
  setupAssigned('post_progress_review_employer', rows);
  const sources = rows.map(row => ({
    key: row.sourceKey, title: row.sourceTitle, subtitle: row.sourceSubtitle, type: 'review', label: row.sourceLabel,
    startsAt: row.sourceStartsAt, assignedCount: 1, responseCount: Number(row.responseStatus === 'completed'),
  }));
  vi.mocked(feedbackApi.recipients).mockImplementation(async (_id, search, page = 1, pageSize = 50, source) => {
    const recipients = rows.filter(row => (!source || row.sourceKey === source) && (!search || row.relatedLearnerName === search));
    return { sources, recipients, lectures: [], total: recipients.length, page, pageSize };
  });

  fireEvent.click(await screen.findByRole('button', { name: assignedListName(2) }));
  const dialog = within(await screen.findByRole('dialog'));
  expect(dialog.getByRole('button', { name: 'By coach', pressed: true })).toBeVisible();
  fireEvent.click(dialog.getByRole('button', { name: 'All assignments' }));
  const table = within(await dialog.findByRole('table'));
  expect(table.getByRole('columnheader', { name: 'Learner' })).toBeVisible();
  const complete = within(table.getByRole('row', { name: /First manager/ }));
  expect(complete.getByText('First learner')).toBeVisible();
  expect(complete.getByText('Completed 01 Jul 2026, 23:30')).toBeVisible();
  expect(complete.getByText('Assigned 02 Jul 2026, 00:30')).toBeVisible();
  expect(complete.getByText('Sent')).toBeVisible();
  const pending = within(table.getByRole('row', { name: /Second manager/ }));
  expect(pending.getByText('Second learner')).toBeVisible();
  expect(pending.getByText('Pending link')).toBeVisible();
  expect(pending.getByText('The employer needs an active portal account.')).toBeVisible();
  expect(pending.getByText('No email recorded')).toBeVisible();
  expect(pending.getByText('Not sent')).toBeVisible();

  fireEvent.change(dialog.getByRole('searchbox'), { target: { value: 'Second learner' } });
  await waitFor(() => expect(feedbackApi.recipients).toHaveBeenCalledWith(5, 'Second learner', 1, 50, ''));
  expect(await dialog.findByText('Second manager')).toBeVisible();
  expect(dialog.queryByText('First manager')).not.toBeInTheDocument();
  fireEvent.change(dialog.getByRole('combobox', { name: 'Filter by review' }), { target: { value: 'review:1' } });
  expect(await dialog.findByText('No assignments match these filters.')).toBeVisible();
  fireEvent.click(dialog.getByRole('button', { name: 'Clear filters' }));
  expect(await dialog.findByText('Showing 1–2 of 2 assignments')).toBeVisible();
  expect(dialog.getByRole('searchbox')).toHaveValue('');
  fireEvent.click(dialog.getByRole('button', { name: 'Back' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});

it('opens the employer link by coach and keeps each manager with their own review in both views', async () => {
  const coach = { key: 'email:coach@example.test', name: 'Current coach A', email: 'coach@example.test' };
  const learner = { learnerId: '71', learnerName: 'Example learner', email: '', programme: 'Design' };
  const first: FeedbackRecipient = {
    ...learner, key: 'review-1', recipientType: 'employer', relatedLearnerName: learner.learnerName,
    learnerName: 'Manager A', email: 'first@example.test', source: 'completed_review',
    sourceType: 'review', sourceKey: 'review:1', sourceTitle: 'First review', sourceSubtitle: '', sourceLabel: 'Completed review',
    deliveryId: null, occurrenceKey: '1', sessionTitle: '', sessionStartsAt: null, moduleName: '', dueDate: null,
    assignedAt: '2026-07-31T23:30:00Z', sourceStartsAt: '2026-07-30T10:00:00Z', formVersion: 1,
    responseStatus: 'completed', assignmentEmail: { status: 'sent', sentAt: '2026-07-31T23:45:00Z' },
  };
  const second: FeedbackRecipient = {
    ...first, key: 'review-2', sourceKey: 'review:2', sourceTitle: 'Second review', formVersion: 2,
    learnerName: 'Manager B', email: '', responseStatus: 'pending_link', pendingReason: 'missing_employer_account',
    assignmentEmail: { status: 'not_sent', sentAt: null },
  };
  const counts = { reviewCount: 2, completedCount: 1, remainingCount: 1 };
  vi.mocked(feedbackApi.recipientsByCoach).mockImplementation(async (_id, _search, key = '') => ({
    coaches: [{ ...coach, ...counts, learnerCount: 1 }], coachKey: key,
    learners: key ? [{ ...learner, ...counts, coachName: coach.name, reviews: [first, second] }] : [],
    totalLearners: 1, totalReviews: 2, totalCompleted: 1, page: 1, pageSize: 25, pages: 1,
  }));
  const date = '2026-08-01';
  vi.mocked(feedbackApi.recipientsByDay).mockImplementation(async (_id, filters) => ({
    from: date, to: date, timeZone: 'Europe/London', coaches: [coach], day: filters.day,
    days: [{ date, learnerCount: 1, assignmentCount: 2 }], dayPage: 1, dayPages: 1, totalDays: 1,
    totalLearners: 1, totalAssignments: 2, undatedCount: 0, selectedTotal: 2, page: 1, pageSize: 25, pages: 1,
    assignments: filters.day ? [first, second].map(row => ({ ...row, coachName: coach.name, coachEmail: coach.email })) : [],
  }));
  setupAssigned('post_progress_review_employer', [first, second], '/engagement/reports/feedback?tab=forms&assigned=5&source=all');
  const dialog = within(await screen.findByRole('dialog'));
  expect(dialog.getByRole('button', { name: 'By coach', pressed: true })).toBeVisible();
  fireEvent.click(await dialog.findByRole('button', { name: /Current coach A.*1 student.*2 reviews/ }));
  fireEvent.click(await dialog.findByText('Example learner'));
  const reviews = within(dialog.getByRole('list', { name: 'Example learner reviews' }));
  const sent = within(reviews.getByText('First review').closest('li')!);
  expect(sent.getByText('Manager A')).toBeVisible();
  expect(sent.getByText('first@example.test')).toBeVisible();
  expect(sent.getByText('Completed')).toBeVisible();
  expect(sent.getByText(/00:45 BST/)).toBeVisible();
  const unlinked = within(reviews.getByText('Second review').closest('li')!);
  expect(unlinked.getByText('Manager B')).toBeVisible();
  expect(unlinked.getByText('Pending link')).toBeVisible();
  expect(unlinked.getByText('The employer needs an active portal account.')).toBeVisible();
  expect(unlinked.getByText('Not sent')).toBeVisible();
  fireEvent.change(dialog.getByRole('searchbox'), { target: { value: 'Manager A' } });
  await waitFor(() => expect(feedbackApi.recipientsByCoach).toHaveBeenLastCalledWith(5, 'Manager A', '', 1));
  fireEvent.click(dialog.getByRole('button', { name: 'Daily assignments' }));
  fireEvent.click(await dialog.findByRole('button', { name: /01 Aug 2026.*1 student.*2 assignments/ }));
  const daily = within(await dialog.findByRole('table', { name: 'Assigned employers for selected day' }));
  expect(daily.getByRole('columnheader', { name: 'Line manager' })).toBeVisible();
  expect(daily.getByRole('row', { name: /Example learner.*Manager A.*First review.*Completed.*Sent/ })).toBeVisible();
  expect(daily.getByRole('row', { name: /Example learner.*Manager B.*Second review.*Pending link.*Not sent/ })).toBeVisible();
  expect(feedbackApi.recipients).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole('button', { name: 'Back' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByRole('button', { name: assignedListName(2) })).toBeVisible();
});

it('honours existing links to a specific line manager review', async () => {
  setupAssigned('post_progress_review_employer', [], '/engagement/reports/feedback?tab=forms&assigned=5&source=review:12');
  const dialog = within(await screen.findByRole('dialog'));
  expect(dialog.getByRole('button', { name: 'All assignments', pressed: true })).toBeVisible();
  await waitFor(() => expect(feedbackApi.recipients).toHaveBeenCalledWith(5, '', 1, 50, 'review:12'));
  expect(feedbackApi.recipientsByCoach).not.toHaveBeenCalled();
});

it('closes the assigned list in one step after paging through recipients', async () => {
  setupAssigned('general');
  vi.mocked(feedbackApi.recipients).mockImplementation(async (_id, _search, page = 1) => ({
    recipients: [], sources: [], lectures: [], total: 51, page, pageSize: 50,
  }));
  fireEvent.click(await screen.findByRole('button', { name: assignedListName(2) }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(await within(dialog).findByRole('button', { name: 'Next' }));
  expect(await within(dialog).findByText('Page 2 of 2')).toBeVisible();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Back' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByRole('button', { name: assignedListName(2) })).toBeVisible();
});

it('shows the email status and London send time for each lecture recipient', async () => {
  const lecture = {
    key: 'lecture-1-11', learnerId: '11', learnerName: 'Example learner A', email: 'a@example.test', programme: '',
    source: 'attendance', deliveryId: 1, occurrenceKey: 'lecture-1', sourceKey: 'lecture:1', sourceType: 'lecture',
    sourceLabel: 'Lecture attendance', sourceTitle: 'Week 1', sourceSubtitle: 'Workshop', sourceStartsAt: null,
    sessionTitle: 'Week 1', sessionStartsAt: null, moduleName: '', assignedAt: null, dueDate: null,
    responseStatus: 'not_started', formVersion: 1,
  } as const;
  const sentAt = '2026-07-31T19:15:00Z';
  setupAssigned('post_lecture', [
    { ...lecture, assignmentEmail: { status: 'sent', sentAt } },
    { ...lecture, key: 'lecture-1-12', learnerId: '12', learnerName: 'Example learner B', assignmentEmail: { status: 'pending', sentAt: null } },
    { ...lecture, key: 'lecture-1-13', learnerId: '13', learnerName: 'Example learner C', assignmentEmail: { status: 'uncertain', sentAt: null } },
    { ...lecture, key: 'lecture-1-14', learnerId: '14', learnerName: 'Example learner D' },
  ]);
  fireEvent.click(await screen.findByRole('button', { name: assignedListName(4) }));
  const dialog = await screen.findByRole('dialog');
  const sent = (await within(dialog).findByText('Example learner A')).closest('tr')!;
  expect(within(dialog).getByRole('columnheader', { name: 'Email status' })).toBeInTheDocument();
  expect(within(sent).getByText('Sent', { exact: true })).toBeInTheDocument();
  const time = within(sent).getByText(/31 Jul 2026.*20:15 BST/);
  expect(time).toHaveAttribute('datetime', sentAt);
  expect(within(dialog).getByText('Pending', { exact: true })).toBeInTheDocument();
  expect(within(dialog).getByText('Send status unknown')).toBeInTheDocument();
  expect(within(dialog).getByText('Status unavailable')).toBeInTheDocument();
});

it.each([
  ['post_mcm_review', 'MCM', 'Monthly coaching review'],
  ['post_progress_review', 'Progress Review', 'Progress Review'],
] as const)('opens %s by coach and shows the same review and email status in the daily view', async (formType, label, title) => {
  const review: FeedbackRecipient = {
    key: 'review-1', learnerId: '11', learnerName: 'Example learner', email: 'learner@example.test', programme: 'Synthetic',
    deliveryId: null, occurrenceKey: 'review-1', source: 'completed_review', sourceKey: 'review:1', sourceType: 'review',
    sourceLabel: 'Completed review', sourceTitle: formType === 'post_mcm_review' ? title : '', sourceSubtitle: '', sourceStartsAt: null,
    sessionTitle: '', sessionStartsAt: null, moduleName: '', assignedAt: '2026-07-31T18:00:00Z', dueDate: null,
    responseStatus: 'not_started', formVersion: 1, assignmentEmail: { status: 'sent', sentAt: '2026-07-31T19:15:00Z' },
  };
  const coach = { key: 'email:coach@example.test', name: 'Example coach', email: 'coach@example.test' };
  const counts = { reviewCount: 1, completedCount: 0, remainingCount: 1 };
  vi.mocked(feedbackApi.recipientsByCoach).mockImplementation(async (_formId, _search, key = '') => ({
    coaches: [{ ...coach, learnerCount: 1, ...counts }], coachKey: key,
    learners: key ? [{ ...review, ...counts, coachName: coach.name, reviews: [review] }] : [],
    totalLearners: 1, totalReviews: 1, totalCompleted: 0, page: 1, pageSize: 25, pages: 1,
  }));
  const date = '2026-07-31';
  vi.mocked(feedbackApi.recipientsByDay).mockImplementation(async (_formId, filters) => ({
    from: date, to: date, timeZone: 'Europe/London', coaches: [coach],
    days: [{ date, learnerCount: 1, assignmentCount: 1 }], day: filters.day,
    dayPage: 1, dayPages: 1, totalDays: 1, totalLearners: 1, totalAssignments: 1, undatedCount: 0,
    assignments: filters.day ? [{ ...review, coachName: coach.name, coachEmail: coach.email }] : [],
    selectedTotal: 1, page: 1, pageSize: 25, pages: 1,
  }));
  setupAssigned(formType);
  fireEvent.click(await screen.findByRole('button', { name: assignedListName(2) }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByRole('heading', { name: 'Assigned learners — Workshop feedback' })).toBeVisible();
  const views = within(dialog).getByRole('group', { name: `${label} assignment view` });
  expect(within(views).getByRole('button', { name: 'By coach', pressed: true })).toBeVisible();
  fireEvent.click(await within(dialog).findByRole('button', { name: /Example coach/ }));
  fireEvent.click(await within(dialog).findByText('Example learner'));
  expect(feedbackApi.recipientsByCoach).toHaveBeenCalledWith(5, '', coach.key, 1);
  expect(within(dialog).getByText(title)).toBeVisible();
  expect(within(dialog).getByText('Email status')).toBeVisible();
  expect(within(dialog).getByText(/20:15 BST/)).toBeVisible();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Daily assignments' }));
  fireEvent.click(await within(dialog).findByRole('button', { name: /31 Jul 2026.*assignment/ }));
  const daily = await within(dialog).findByRole('table', { name: 'Assigned learners for selected day' });
  expect(within(daily).getByRole('columnheader', { name: 'Student' })).toBeVisible();
  expect(within(daily).getByText(title)).toBeVisible();
  expect(within(daily).getByRole('columnheader', { name: 'Email status' })).toBeVisible();
  expect(within(daily).getByText(/20:15 BST/)).toBeVisible();
  expect(feedbackApi.recipients).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Back' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByRole('button', { name: assignedListName(2) })).toBeVisible();
});

it('searches across all coaches in the Progress Review assignment list', async () => {
  vi.mocked(feedbackApi.recipientsByCoach).mockResolvedValue({
    coaches: [], coachKey: '', learners: [], totalLearners: 0, totalReviews: 0, totalCompleted: 0,
    page: 1, pageSize: 25, pages: 1,
  });
  setupAssigned('post_progress_review');
  fireEvent.click(await screen.findByRole('button', { name: assignedListName(2) }));
  const dialog = await screen.findByRole('dialog');
  expect(await within(dialog).findByText('No Progress Review feedback assignments yet.')).toBeVisible();
  fireEvent.change(within(dialog).getByRole('searchbox', { name: 'Find a coach or learner' }), { target: { value: 'Example' } });
  expect(await within(dialog).findByText('No coaches or learners match your search.')).toBeVisible();
  expect(feedbackApi.recipientsByCoach).toHaveBeenLastCalledWith(5, 'Example', '', 1);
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

function HistoryControls() {
  const navigate = useNavigate();
  const location = useLocation();
  return <><output data-testid="url">{location.search}</output>
    <button onClick={() => navigate(-1)}>History back</button>
    <button onClick={() => navigate(1)}>History forward</button></>;
}

it('opens a direct response without loading any list or report, and closes to its parent', async () => {
  vi.mocked(feedbackApi.response).mockResolvedValue({ response: response({ id: 91 }) });
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [], summary: {} } as never);
  vi.mocked(feedbackApi.responses).mockResolvedValue({ responses: [] });
  render(<MemoryRouter initialEntries={['/engagement/reports/feedback?tab=responses&formId=5&response=91']}>
    <HistoryControls /><FeedbackPage />
  </MemoryRouter>);
  const dialog = await screen.findByRole('dialog');
  expect(feedbackApi.response).toHaveBeenCalledWith(91);
  expect(feedbackApi.responses).not.toHaveBeenCalled();
  expect(feedbackApi.listForms).not.toHaveBeenCalled();
  expect(feedbackApi.analytics).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Back' }));
  await screen.findByRole('table', { name: 'Feedback responses' });
  expect(screen.getByTestId('url')).toHaveTextContent('?tab=responses&formId=5');
  expect(feedbackApi.responses).toHaveBeenCalledWith({ formId: 5, includeVersions: true, includeQrResponses: true });
});

it('gives a pasted response one parent entry for browser Back and Forward, even in StrictMode', async () => {
  vi.mocked(feedbackApi.response).mockResolvedValue({ response: response({ id: 91 }) });
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [], summary: {} } as never);
  vi.mocked(feedbackApi.responses).mockResolvedValue({ responses: [] });
  render(<StrictMode><MemoryRouter initialEntries={['/engagement/reports/feedback?tab=responses&status=completed&response=91']}>
    <HistoryControls /><FeedbackPage />
  </MemoryRouter></StrictMode>);
  await screen.findByText('Example guest');
  expect(feedbackApi.responses).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('History back'));
  expect(screen.getByTestId('url').textContent).toBe('?tab=responses&status=completed');
  await screen.findByRole('table', { name: 'Feedback responses' });
  fireEvent.click(screen.getByText('History forward'));
  const dialog = await screen.findByRole('dialog', { name: 'Feedback response' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Close Feedback response' }));
  expect(screen.getByTestId('url').textContent).toBe('?tab=responses&status=completed');
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('closes the response popup one step at a time and restores the filtered table and keyboard focus', async () => {
  const row = response({ formType: 'post_progress_review', learnerName: 'Example reviewer' });
  vi.mocked(feedbackApi.response).mockResolvedValue({ response: row });
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [], summary: {} } as never);
  vi.mocked(feedbackApi.responses).mockResolvedValue({ responses: [row] });
  render(<MemoryRouter initialEntries={['/?tab=forms', '/?tab=responses']}>
    <HistoryControls /><FeedbackPage />
  </MemoryRouter>);
  const search = await screen.findByLabelText('Search respondent');
  fireEvent.change(search, { target: { value: 'Example' } });
  const trigger = screen.getByRole('button', { name: row.formTitle });
  trigger.focus();
  fireEvent.click(trigger);
  await screen.findByRole('button', { name: 'Export PDF' });
  const dialog = screen.getByRole('dialog', { name: 'Feedback response' });
  expect(dialog).toHaveAttribute('aria-modal', 'true');
  expect(within(dialog).getByRole('button', { name: 'Close Feedback response' })).toHaveFocus();
  fireEvent.keyDown(document, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(trigger).toHaveFocus();
  expect(search).toHaveValue('Example');
  expect(screen.getByTestId('url').textContent).toBe('?tab=responses');
  fireEvent.click(screen.getByText('History back'));
  expect(screen.getByTestId('url').textContent).toBe('?tab=forms');
});

it('does not go back again when an assignment finishes after the dialog has closed', async () => {
  const form = { id: 5, title: 'Workshop feedback', status: 'published', formType: 'general' } as FeedbackForm;
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [form], summary: {} } as never);
  vi.mocked(feedbackApi.learners).mockResolvedValue({ learners: [] });
  vi.mocked(feedbackApi.responses).mockResolvedValue({ responses: [] });
  let finish!: () => void;
  vi.mocked(feedbackApi.assign).mockReturnValue(new Promise<void>(resolve => { finish = resolve; }));
  const notice = vi.spyOn(Swal, 'fire').mockResolvedValue({ isConfirmed: true, isDenied: false, isDismissed: false });
  render(<MemoryRouter initialEntries={['/?tab=responses', '/?tab=forms']}>
    <HistoryControls /><FeedbackPage />
  </MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Assign' }));
  const dialog = within(screen.getByRole('dialog'));
  fireEvent.click(dialog.getByRole('button', { name: 'All Learners' }));
  fireEvent.click(dialog.getByRole('button', { name: 'Assign' }));
  fireEvent.click(screen.getByText('History back'));
  expect(screen.queryByRole('dialog')).toBeNull();
  await act(async () => { finish(); });
  expect(notice).toHaveBeenCalledOnce();
  expect(screen.getByTestId('url').textContent).toBe('?tab=forms');
});

it('returns from a review to the same filtered Analytics page without repeating list reads', async () => {
  const answers = Array.from({ length: 6 }, (_, index) => ({
    responseId: index + 1, formTitle: 'Synthetic employer feedback', version: 1, classification: 'neutral',
    scoredQuestions: 3, score: 62.5, submittedAt: '2026-12-10T10:00:00Z',
  }));
  vi.mocked(feedbackApi.insightsDashboard).mockResolvedValue({ analytics: {
    groups: [], modules: [], questionMetrics: [], coverage: { rate: 10, assigned: 60, submitted: 6 },
    insights: { categories: [], classification: {
      responses: answers, total: 6, positive: 0, neutral: 6, negative: 0, unscored: 0, byType: [],
    } },
  } } as never);
  vi.mocked(feedbackApi.qualityTickets).mockResolvedValue({ tickets: {}, automationReady: true });
  vi.mocked(feedbackApi.response).mockResolvedValue({ response: response({ id: 6 }) });
  render(<MemoryRouter initialEntries={['/engagement/reports/feedback?tab=analytics&type=post_progress_review_employer&weeks=4&reviewPage=2']}>
    <HistoryControls /><FeedbackPage />
  </MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Review response 6' }));
  await screen.findByRole('dialog');
  expect(screen.getByTestId('url')).toHaveTextContent('reviewPage=2&response=6');
  fireEvent.click(screen.getByText('History back'));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByText('2 / 2')).toBeInTheDocument();
  expect(screen.getByLabelText('Analytics feedback type')).toHaveValue('post_progress_review_employer');
  expect(screen.getByLabelText('Analytics date range')).toHaveValue('4');
  fireEvent.click(screen.getByText('History forward'));
  expect(await screen.findByRole('dialog')).toBeInTheDocument();
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Back' }));
  expect(screen.getByTestId('url')).not.toHaveTextContent('response=6');
  expect(feedbackApi.response).toHaveBeenCalledTimes(1);
  expect(feedbackApi.insightsDashboard).toHaveBeenCalledTimes(1);
  expect(feedbackApi.qualityTickets).toHaveBeenCalledTimes(1);
  expect(feedbackApi.qualityTickets).toHaveBeenCalledWith([6]);
  expect(feedbackApi.listForms).not.toHaveBeenCalled();
  expect(feedbackApi.responses).not.toHaveBeenCalled();
});

it('returns to the saved Forms filter and scroll position after opening that form’s responses', async () => {
  const form = { id: 5, title: 'Workshop feedback', status: 'published', formType: 'general' } as FeedbackForm;
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [form], summary: {} } as never);
  vi.mocked(feedbackApi.responses).mockResolvedValue({ responses: [response()] });
  render(<MemoryRouter initialEntries={['/engagement/reports/feedback?tab=forms']}>
    <HistoryControls /><FeedbackPage />
  </MemoryRouter>);
  const list = await screen.findByRole('region', { name: 'Scroll feedback forms' });
  fireEvent.change(screen.getByLabelText('Search forms'), { target: { value: 'Workshop' } });
  list.scrollTop = 180;
  fireEvent.click(within(list).getByRole('button', { name: 'Responses' }));
  await screen.findByRole('table', { name: 'Feedback responses' });
  expect(screen.getByTestId('url')).toHaveTextContent('tab=responses&formId=5');
  expect(screen.getByTestId('url')).not.toHaveTextContent('Workshop');
  fireEvent.click(screen.getByText('History back'));
  expect(screen.getByLabelText('Search forms')).toHaveValue('Workshop');
  expect(screen.getByRole('region', { name: 'Scroll feedback forms' }).scrollTop).toBe(180);
  expect(feedbackApi.listForms).toHaveBeenCalledTimes(1);
  expect(feedbackApi.analytics).not.toHaveBeenCalled();
});


const rating = {
  id: 7, caseId: 52, viaCall: false, rating: 3, percentage: 50,
  completedAt: '2026-10-10T10:00:00Z', classification: 'neutral', status: 'open',
} as const;
const satisfaction = { ...rating, answers: { note: 'Synthetic comment' }, reviewedAt: null, version: 1 };
const ratings = { total: 16, open: 1, positive: 15, neutral: 1, negative: 0, importedAt: null, pageSize: 15, items: [rating] };

it('loads only assigned satisfaction summaries and restores the source and page on Back', async () => {
  vi.mocked(feedbackApi.satisfaction).mockResolvedValue(ratings);
  vi.mocked(feedbackApi.satisfactionDetail).mockResolvedValue(satisfaction);
  render(<MemoryRouter initialEntries={['/?tab=satisfaction&satSource=without&satPage=2']}><FeedbackPage /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: /Without a call.*Case #52/ }));
  expect(await screen.findByText('Synthetic comment')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: /Back to satisfaction/ }));
  expect(await screen.findByText('Page 2')).toBeTruthy();
  expect((screen.getByRole('combobox', { name: /Source/ }) as HTMLSelectElement).value).toBe('without');
  expect(feedbackApi.satisfaction).toHaveBeenCalledTimes(1);
  expect(feedbackApi.satisfaction).toHaveBeenCalledWith('page=2&source=without&band=all&status=all');
  expect(feedbackApi.listForms).not.toHaveBeenCalled();
  expect(feedbackApi.responses).not.toHaveBeenCalled();
  expect(feedbackApi.analytics).not.toHaveBeenCalled();
});

it('opens only the linked case, reviews it once and refreshes the returned list', async () => {
  const reviewed = { ...satisfaction, status: 'reviewed' as const, version: 2 };
  vi.mocked(feedbackApi.satisfactionDetail).mockResolvedValueOnce(satisfaction).mockResolvedValue(reviewed);
  vi.mocked(feedbackApi.reviewSatisfaction).mockResolvedValue(reviewed);
  vi.mocked(feedbackApi.satisfaction).mockResolvedValue({ ...ratings, items: [reviewed], open: 0 });
  render(<MemoryRouter initialEntries={['/?tab=satisfaction&satisfactionId=7']}><FeedbackPage /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Mark as reviewed' }));
  expect(await screen.findByRole('button', { name: 'Reopen follow-up' })).toBeTruthy();
  expect(feedbackApi.satisfaction).not.toHaveBeenCalled();
  expect(feedbackApi.reviewSatisfaction).toHaveBeenCalledWith(7, 'reviewed', 1);
  fireEvent.click(screen.getByRole('button', { name: /Back to satisfaction/ }));
  expect(await screen.findByText(/16 responses .* 0 to review/)).toBeTruthy();
  expect(screen.queryByText('Synthetic comment')).toBeNull();
});
