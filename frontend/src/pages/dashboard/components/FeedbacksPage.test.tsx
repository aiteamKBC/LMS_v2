import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { feedbackApi, type FeedbackQualityTicket } from '@/api/feedback';
import FeedbacksPage from './FeedbacksPage';

vi.mock('@/api/feedback', () => ({ feedbackApi: {
  insightsDashboard: vi.fn(), qualityTickets: vi.fn(), qualityTicketDetail: vi.fn(), updateQualityTicket: vi.fn(),
  response: vi.fn(), createQualityTicket: vi.fn(), lectureReviews: vi.fn(), confirmLecturer: vi.fn(),
} }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { id: 7 } } }) }));

const summary = (id: number, status: string): FeedbackQualityTicket => ({
  id: 'ticket-' + id, publicId: 'KBC-' + id, status, assignedTo: 'Quality Reviewer', assignedAccountId: 8,
  notesCount: 0, lastUpdate: '2026-11-29T09:00:00Z', version: 'a'.repeat(64), syncPending: false, notes: [],
});
const ticketMap: Record<string, FeedbackQualityTicket> = { '1': summary(1, 'Open'), '2': summary(2, 'Closed') };
const rows = [
  { responseId: 1, respondent: 'Synthetic Learner One', classification: 'negative', score: 20 },
  { responseId: 2, respondent: 'Synthetic Employer Two', classification: 'neutral', score: 60 },
  { responseId: 3, respondent: 'Synthetic Learner Three', classification: 'positive', score: 95 },
].map(row => ({ ...row, formId: 10, formTitle: 'Session Feedback', formType: 'post_lecture', version: 1,
  scoredQuestions: 2, submittedAt: '2026-11-28T10:00:00Z', contextTitle: 'Synthetic Session', groupName: 'Group A' }));
const report = { forms: [{ id: 10, title: 'Session Feedback', formType: 'post_lecture' }], groups: [{ id: 'g1', name: 'Group A' }],
  insights: { classification: { total: 3, positive: 1, neutral: 1, negative: 1, unscored: 0, responses: rows } } };

function show(url = '/curriculum/quality-demo?view=feedbacks') {
  return render(<MemoryRouter initialEntries={[url]}><FeedbacksPage /></MemoryRouter>);
}
async function loaded() { await screen.findByText('KBC-1'); }
async function openTicket() {
  fireEvent.click(screen.getByRole('button', { name: 'View feedback response 1' }));
  return screen.findByRole('region', { name: 'Quality ticket management' });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(feedbackApi.insightsDashboard).mockResolvedValue({ analytics: report } as never);
  vi.mocked(feedbackApi.qualityTickets).mockImplementation(async () => ({ tickets: structuredClone(ticketMap), automationReady: true }));
  vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValue({ ticket: summary(1, 'Open'), assignees: [{ id: 8, name: 'Quality Reviewer' }, { id: 9, name: 'Other Reviewer' }] });
  vi.mocked(feedbackApi.response).mockResolvedValue({ response: { id: 1, formTitle: 'Session Feedback', submittedAt: '2026-11-28T10:00:00Z', sections: [] } } as never);
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });

describe('Feedbacks workspace', () => {
  const reviews = {
    lectures: [{ id: 5, revision: 3, session: 'Design workshop', scheduled: 'Other Tutor',
      group: 'Group A', reason: 'multiple_teachers', startsAt: '2026-07-01T09:00:00Z' }],
    teachers: [{ id: 17, name: 'Sample Teacher' }],
  };
  it('limits verified speakers to their lecture and submits the selected speaker key', async () => {
    const speakers = [
      { key: 'visit', visiting: true, name: 'Visiting Teacher', displayName: 'Current Name' },
      { key: 'shared', visiting: false, name: 'Shared Name', displayName: 'Shared Name' },
    ];
    vi.mocked(feedbackApi.lectureReviews).mockResolvedValue({ ...reviews, lectures: [
      { ...reviews.lectures[0], speakers }, { ...reviews.lectures[0], id: 6, session: 'Another lecture', speakersUnavailable: true },
    ] });
    vi.mocked(feedbackApi.confirmLecturer).mockRejectedValueOnce(new Error('Reload the list.'))
      .mockResolvedValueOnce({ confirmed: 5, teacher: 'Visiting Teacher' });
    show('/curriculum/quality-demo?view=feedbacks&lecturers=review');
    const [first, second] = await screen.findAllByRole('combobox', { name: 'Lecturer' });
    const visitors = within(first).getByRole('group', { name: 'Visiting lecturers from this lecture' });
    expect(within(visitors).getByRole('option', { name: /Visiting Teacher.*Current Name/ })).toBeVisible();
    expect(within(first).getByRole('group', { name: 'Verified staff name' })).toHaveTextContent('Shared Name');
    expect(screen.getByText(/Could not check the speakers/)).toBeVisible();
    expect(within(second).queryByRole('option', { name: /Visiting Teacher/ })).toBeNull();
    expect(within(second).getByRole('option', { name: 'Sample Teacher' })).toBeVisible();
    fireEvent.change(first, { target: { value: 'speaker:visit' } });
    expect(screen.getByText(/Visiting lecturer .* Visiting Teacher .*shown as Current Name/)).toBeVisible();
    const [save] = screen.getAllByRole('button', { name: 'Confirm lecturer' });
    fireEvent.click(save);
    expect(await screen.findByRole('alert')).toHaveTextContent('Reload the list.');
    expect(first).toHaveValue('speaker:visit');
    expect(feedbackApi.confirmLecturer).toHaveBeenCalledWith(5, 3, { speakerKey: 'visit' });
    fireEvent.click(save);
    expect(await screen.findByText(/Saved Visiting Teacher/)).toBeVisible();
    expect(screen.queryByText('Design workshop')).toBeNull();
    expect(screen.getByText('Another lecture')).toBeVisible();
  });

  it('defers the linked response and list until their respective overlays close', async () => {
    vi.mocked(feedbackApi.lectureReviews).mockResolvedValue(reviews);
    show('/curriculum/quality-demo?view=feedbacks&response=1&lecturers=review');
    await screen.findByRole('combobox', { name: 'Lecturer' });
    expect(feedbackApi.response).not.toHaveBeenCalled();
    expect(feedbackApi.qualityTicketDetail).not.toHaveBeenCalled();
    expect(feedbackApi.insightsDashboard).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Close Review lecturers' }));
    await screen.findByRole('region', { name: 'Quality ticket management' });
    expect(feedbackApi.response).toHaveBeenCalledWith(1);
    expect(feedbackApi.insightsDashboard).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Close Feedback response' }));
    await loaded();
    expect(feedbackApi.insightsDashboard).toHaveBeenCalledTimes(1);
  });

  it('opens lecturer review on demand and returns to the cached list', async () => {
    vi.mocked(feedbackApi.lectureReviews).mockResolvedValue(reviews);
    show(); await loaded();
    expect(feedbackApi.lectureReviews).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Review lecturers' }));
    expect(await screen.findByText('Design workshop')).toBeVisible();
    expect(screen.getByText(/confirmation can trigger feedback emails/i)).toBeVisible();
    expect(screen.getByText(/10:00 · Group A/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Close Review lecturers' }));
    await waitFor(() => expect(screen.queryByText('Design workshop')).toBeNull());
    expect(feedbackApi.insightsDashboard).toHaveBeenCalledTimes(1);
    expect(feedbackApi.confirmLecturer).not.toHaveBeenCalled();
  });

  it('deep links without fetching the report and keeps the selection on a failed save', async () => {
    vi.mocked(feedbackApi.lectureReviews).mockResolvedValue(reviews);
    vi.mocked(feedbackApi.confirmLecturer).mockRejectedValueOnce(new Error('Try again'))
      .mockResolvedValueOnce({ confirmed: 5, teacher: 'Sample Teacher' });
    show('/curriculum/quality-demo?view=feedbacks&lecturers=review');
    const select = await screen.findByRole('combobox', { name: 'Lecturer' });
    const save = screen.getByRole('button', { name: 'Confirm lecturer' });
    expect(save).toBeDisabled();
    fireEvent.change(select, { target: { value: '17' } });
    fireEvent.click(save);
    expect(await screen.findByRole('alert')).toHaveTextContent('Try again');
    expect(select).toHaveValue('17');
    expect(feedbackApi.confirmLecturer).toHaveBeenCalledWith(5, 3, 17);
    fireEvent.click(save);
    expect(await screen.findByText('No lectures need review.')).toBeVisible();
    expect(feedbackApi.insightsDashboard).not.toHaveBeenCalled();
    expect(feedbackApi.qualityTickets).not.toHaveBeenCalled();
  });
  it('counts and shows only positive responses without tickets while preserving all responses in All', async () => {
    const responses = [
      ...rows,
      { ...rows[2], responseId: 4, respondent: 'Synthetic positive with ticket' },
      { ...rows[2], responseId: 5, respondent: 'Synthetic unscored', classification: 'unscored', score: null },
    ];
    vi.mocked(feedbackApi.insightsDashboard).mockResolvedValue({ analytics: {
      ...report, insights: { classification: { ...report.insights.classification, total: 5, positive: 2, unscored: 1, responses } },
    } } as never);
    vi.mocked(feedbackApi.qualityTickets).mockResolvedValue({ tickets: { '4': summary(4, 'Open') }, automationReady: true });
    show(); await screen.findByText('KBC-4');
    const without = screen.getByRole('button', { name: /^Without a ticket 1$/ });
    fireEvent.click(without);
    expect(screen.getByText('Synthetic Learner Three')).toBeInTheDocument();
    for (const name of ['Synthetic Learner One', 'Synthetic Employer Two', 'Synthetic positive with ticket', 'Synthetic unscored']) {
      expect(screen.queryByText(name)).not.toBeInTheDocument();
    }
    expect(screen.getAllByRole('button', { name: /^View feedback response / })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: /^All responses 5$/ }));
    expect(screen.getAllByRole('button', { name: /^View feedback response / })).toHaveLength(5);
    expect(feedbackApi.createQualityTicket).not.toHaveBeenCalled();
    expect(feedbackApi.updateQualityTicket).not.toHaveBeenCalled();
  });

  it('assigns directly from the correct row without opening View or loading feedback answers', async () => {
    const updated = { ...summary(2, 'Closed'), assignedAccountId: 9, assignedTo: 'Other Reviewer' };
    vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValue({ ticket: summary(2, 'Closed'), assignees: [{ id: 8, name: 'Quality Reviewer' }, { id: 9, name: 'Other Reviewer' }] });
    vi.mocked(feedbackApi.updateQualityTicket).mockImplementation(async () => {
      vi.mocked(feedbackApi.qualityTickets).mockResolvedValue({ tickets: { ...ticketMap, '2': updated }, automationReady: true });
      return { ticket: updated };
    });
    show(); await loaded();
    fireEvent.click(screen.getByRole('button', { name: 'Change assignment for feedback response 2' }));
    const editor = screen.getByRole('form', { name: 'Assign feedback response 2' });
    fireEvent.change(await within(editor).findByLabelText('Assigned staff member'), { target: { value: '9' } });
    fireEvent.click(within(editor).getByRole('button', { name: 'Save assignment' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Change assignment for feedback response 2' })).toHaveTextContent('Other Reviewer'));
    expect(screen.getByRole('button', { name: 'Change assignment for feedback response 1' })).toHaveTextContent('Quality Reviewer');
    expect(feedbackApi.updateQualityTicket).toHaveBeenCalledWith(2, expect.objectContaining({ action: 'assign', accountId: 9 }));
    expect(feedbackApi.response).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('changes status directly from the row and refreshes ticket filters without opening View', async () => {
    const updated = summary(1, 'Closed');
    vi.mocked(feedbackApi.updateQualityTicket).mockImplementation(async () => {
      vi.mocked(feedbackApi.qualityTickets).mockResolvedValue({ tickets: { ...ticketMap, '1': updated }, automationReady: true });
      return { ticket: updated };
    });
    show(); await loaded();
    fireEvent.click(screen.getByRole('button', { name: 'Change ticket status for feedback response 1' }));
    const options = screen.getByRole('dialog', { name: 'Update ticket status for feedback response 1' });
    fireEvent.click(await within(options).findByRole('button', { name: 'Closed' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Change ticket status for feedback response 1' })).toHaveTextContent('Closed'));
    await waitFor(() => expect(screen.getByRole('button', { name: /^Closed tickets 2$/ })).toBeInTheDocument());
    expect(feedbackApi.updateQualityTicket).toHaveBeenCalledWith(1, expect.objectContaining({ action: 'status', status: 'Closed' }));
    expect(feedbackApi.response).not.toHaveBeenCalled();
    expect(feedbackApi.createQualityTicket).not.toHaveBeenCalled();
  });

  it('keeps actual ticket states and filters available before automation setup', async () => {
    vi.mocked(feedbackApi.qualityTickets).mockResolvedValue({ tickets: structuredClone(ticketMap), automationReady: false });
    show(); await loaded();
    expect(screen.getByText(/Automatic Quality ticket creation is awaiting database setup/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Open tickets/ })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: /Closed tickets/ }));
    expect(screen.getByText('Synthetic Employer Two')).toBeInTheDocument();
    expect(screen.queryByText('Synthetic Learner One')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^All 3$/ }));
    expect(screen.getByText('Synthetic Learner One')).toBeInTheDocument();
    expect(screen.getByText('Synthetic Employer Two')).toBeInTheDocument();
    expect(screen.getByText('Synthetic Learner Three')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(feedbackApi.createQualityTicket).not.toHaveBeenCalled();
  });

  it('refreshes the open ticket and checks stale table states after returning to the list', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    show(); await loaded(); const panel = await openTicket();
    await within(panel).findByLabelText('Ticket status');
    vi.mocked(feedbackApi.qualityTickets).mockResolvedValue({ tickets: { ...ticketMap, '1': summary(1, 'Closed') }, automationReady: true });
    vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValue({ ticket: summary(1, 'Closed'), assignees: [] });
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(within(panel).getByLabelText('Ticket status')).toHaveValue('Closed');
    expect(feedbackApi.qualityTickets).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Close Feedback response' }));
    await waitFor(() => expect(feedbackApi.qualityTickets).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole('button', { name: /Closed tickets/ }));
    expect(screen.getByText('Synthetic Learner One')).toBeInTheDocument();
    expect(screen.getByText('Synthetic Employer Two')).toBeInTheDocument();
    expect(feedbackApi.createQualityTicket).not.toHaveBeenCalled();
  });

  it('keeps unsaved notes and assignment while external ticket polling runs', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    show(); await loaded(); const panel = await openTicket();
    fireEvent.change(await within(panel).findByLabelText('New internal note'), { target: { value: 'Preserve draft' } });
    fireEvent.change(within(panel).getByLabelText('Assigned staff member'), { target: { value: '9' } });
    const detailCalls = vi.mocked(feedbackApi.qualityTicketDetail).mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(feedbackApi.qualityTicketDetail).toHaveBeenCalledTimes(detailCalls);
    expect(within(panel).getByLabelText('New internal note')).toHaveValue('Preserve draft');
    expect(within(panel).getByLabelText('Assigned staff member')).toHaveValue('9');
  });

  it('shows pending automatic creation distinctly and permits its synchronization retry', async () => {
    const pending = { ...summary(1, 'Pending synchronization'), publicId: '', syncPending: true,
      automationPending: true, automationError: 'General Quality ticket synchronization is pending.' };
    vi.mocked(feedbackApi.qualityTickets).mockResolvedValue({ tickets: { '1': pending }, automationReady: true });
    vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValue({ ticket: pending, assignees: [] });
    vi.mocked(feedbackApi.updateQualityTicket).mockResolvedValue({ ticket: summary(1, 'Open') });
    show(); await screen.findByText('Pending synchronization'); const panel = await openTicket();
    expect(await within(panel).findByText('General Quality ticket synchronization is pending.')).toBeInTheDocument();
    expect(within(panel).getByLabelText('Ticket status')).toBeDisabled();
    expect(within(panel).getByLabelText('New internal note')).toBeDisabled();
    fireEvent.click(within(panel).getByRole('button', { name: 'Retry synchronization' }));
    await waitFor(() => expect(feedbackApi.updateQualityTicket).toHaveBeenCalledWith(1, expect.objectContaining({ action: 'sync' })));
    await waitFor(() => expect(within(panel).getByLabelText('Ticket status')).toBeEnabled());
  });

  it('shows responses beyond the former page boundary without pagination controls', async () => {
    const responses = Array.from({ length: 30 }, (_, index) => ({ ...rows[0], responseId: index + 100, respondent: 'Synthetic response ' + (index + 1) }));
    vi.mocked(feedbackApi.insightsDashboard).mockResolvedValue({ analytics: {
      ...report, insights: { classification: { ...report.insights.classification, total: 30, negative: 30, neutral: 0, positive: 0, responses } },
    } } as never);
    vi.mocked(feedbackApi.qualityTickets).mockResolvedValue({ tickets: {}, automationReady: null });
    show();
    await screen.findByText('Synthetic response 30');
    expect(screen.getAllByRole('button', { name: /^View feedback response / })).toHaveLength(30);
    expect(screen.queryByRole('button', { name: 'Next' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Previous' })).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Synthetic response 30' } });
    expect(screen.getAllByRole('button', { name: /^View feedback response / })).toHaveLength(1);
    expect(screen.getByText('Synthetic response 30')).toBeInTheDocument();
  });

  it('shows all feedback and actual ticket states without creating tickets', async () => {
    show(); await loaded();
    expect(screen.getByText('Synthetic Learner One')).toBeInTheDocument();
    expect(screen.getByText('Synthetic Employer Two')).toBeInTheDocument();
    expect(screen.getByText('Synthetic Learner Three')).toBeInTheDocument();
    expect(screen.getByText('No ticket')).toBeInTheDocument();
    expect(feedbackApi.createQualityTicket).not.toHaveBeenCalled();
  });

  it('combines ticket scope, classification and search, and clears the filters', async () => {
    show(); await loaded();
    fireEvent.click(screen.getByRole('button', { name: /Open tickets/ }));
    expect(screen.queryByText('Synthetic Employer Two')).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'KBC-1' } });
    expect(screen.getByText('Synthetic Learner One')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Without a ticket/ }));
    expect(screen.queryByText('Synthetic Learner One')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(screen.getByText('Synthetic Employer Two')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Closed tickets/ }));
    expect(screen.getByText('Synthetic Employer Two')).toBeInTheDocument();
    expect(screen.queryByText('Synthetic Learner One')).not.toBeInTheDocument();
  });

  it('preserves old classification links and lets users choose other classifications', async () => {
    show('/curriculum/quality-demo?view=feedbacks&classification=review'); await loaded();
    expect(screen.queryByText('Synthetic Learner Three')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Positive 1$/ }));
    expect(screen.getByText('Synthetic Learner Three')).toBeInTheDocument();
    expect(screen.queryByText('Synthetic Learner One')).not.toBeInTheDocument();
  });

  it('passes date, group and form filters to the existing reporting API', async () => {
    show(); await loaded(); fireEvent.click(screen.getByRole('button', { name: 'Filters' }));
    fireEvent.change(screen.getByLabelText('Feedback group'), { target: { value: 'g1' } });
    fireEvent.change(screen.getByLabelText('Submitted from (UK)'), { target: { value: '2026-11-01' } });
    fireEvent.change(screen.getByLabelText('Submitted to (UK)'), { target: { value: '2026-11-29' } });
    fireEvent.change(screen.getByLabelText('Quality feedback form'), { target: { value: '10' } });
    await waitFor(() => expect(feedbackApi.insightsDashboard).toHaveBeenLastCalledWith(expect.objectContaining({ formId: 10, groupId: 'g1', submittedFrom: '2026-11-01', submittedTo: '2026-11-29' })));
  });

  it('keeps responses visible and never labels a failed ticket read as no ticket', async () => {
    vi.mocked(feedbackApi.qualityTickets).mockRejectedValue(new Error('Ticket store offline'));
    show(); await screen.findByText(/Ticket store offline/);
    expect(screen.getByText('Synthetic Learner One')).toBeInTheDocument();
    expect(screen.queryByText('No ticket')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Without a ticket/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /^All responses 3$/ })).toBeEnabled();
  });

  it('manages assignment and internal notes from the response dialog', async () => {
    vi.mocked(feedbackApi.updateQualityTicket).mockImplementation(async (_, action) => ({ ticket: {
      ...summary(1, 'Open'), ...(action.action === 'assign' ? { assignedAccountId: 9, assignedTo: 'Other Reviewer' } : {}),
      ...(action.action === 'note' ? { notesCount: 1, notes: [{ id: 'note-1', body: action.body, author: 'Quality Reviewer', createdAt: '2026-11-29T10:00:00Z' }] } : {}),
    } }));
    show(); await loaded(); const panel = await openTicket();
    await within(panel).findByLabelText('Assigned staff member');
    fireEvent.change(within(panel).getByLabelText('Assigned staff member'), { target: { value: '9' } });
    fireEvent.click(within(panel).getByRole('button', { name: 'Save assignment' }));
    await waitFor(() => expect(feedbackApi.updateQualityTicket).toHaveBeenCalledWith(1, expect.objectContaining({ action: 'assign', accountId: 9, expectedVersion: 'a'.repeat(64) })));
    await waitFor(() => expect(within(panel).getByRole('button', { name: 'Add internal note' })).not.toHaveTextContent('Saving'));
    fireEvent.change(within(panel).getByLabelText('New internal note'), { target: { value: 'Synthetic internal follow-up' } });
    fireEvent.click(within(panel).getByRole('button', { name: 'Add internal note' }));
    await within(panel).findByText('Synthetic internal follow-up');
    expect(feedbackApi.updateQualityTicket).toHaveBeenLastCalledWith(1, expect.objectContaining({ action: 'note', body: 'Synthetic internal follow-up' }));
  });

  it('retains a failed note and reuses its request ID when retrying', async () => {
    vi.mocked(feedbackApi.updateQualityTicket).mockRejectedValue(new Error('Network timeout'));
    show(); await loaded(); const panel = await openTicket();
    const note = await within(panel).findByLabelText('New internal note');
    fireEvent.change(note, { target: { value: 'Keep this note' } });
    fireEvent.click(within(panel).getByRole('button', { name: 'Add internal note' }));
    await within(panel).findByText(/Network timeout/);
    expect(note).toHaveValue('Keep this note');
    fireEvent.click(within(panel).getByRole('button', { name: 'Add internal note' }));
    await waitFor(() => expect(feedbackApi.updateQualityTicket).toHaveBeenCalledTimes(2));
    expect(vi.mocked(feedbackApi.updateQualityTicket).mock.calls[0][1].requestId).toBe(vi.mocked(feedbackApi.updateQualityTicket).mock.calls[1][1].requestId);
  });

  it('warns before discarding an internal note when closing the dialog', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    show(); await loaded(); const panel = await openTicket();
    fireEvent.change(await within(panel).findByLabelText('New internal note'), { target: { value: 'Unsaved note' } });
    fireEvent.click(screen.getByRole('button', { name: 'Close Feedback response' }));
    expect(confirm).toHaveBeenCalled(); expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('keeps unsaved-note protection when retrying the independent answers request', async () => {
    vi.mocked(feedbackApi.response).mockRejectedValue(new Error('Synthetic answers unavailable'));
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    show(); await loaded(); const panel = await openTicket();
    fireEvent.change(await within(panel).findByLabelText('New internal note'), { target: { value: 'Keep this draft' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Retry answers' }));
    await waitFor(() => expect(feedbackApi.response).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole('button', { name: 'Close Feedback response' }));
    expect(confirm).toHaveBeenCalled();
    expect(within(panel).getByLabelText('New internal note')).toHaveValue('Keep this draft');
  });

  it('exposes pending synchronization and recovers it explicitly', async () => {
    vi.mocked(feedbackApi.qualityTicketDetail).mockResolvedValue({ ticket: { ...summary(1, 'Closed'), syncPending: true }, assignees: [] });
    vi.mocked(feedbackApi.updateQualityTicket).mockResolvedValue({ ticket: summary(1, 'Closed') });
    show(); await loaded(); const panel = await openTicket();
    fireEvent.click(await within(panel).findByRole('button', { name: 'Retry synchronization' }));
    await waitFor(() => expect(feedbackApi.updateQualityTicket).toHaveBeenCalledWith(1, expect.objectContaining({ action: 'sync' })));
  });
});

function HistoryControls() {
  const location = useLocation();
  const navigate = useNavigate();
  return <><output data-testid="url">{location.search}</output><button onClick={() => navigate(-1)}>Browser back</button></>;
}

it('loads only one ticket and its answers from a direct link', async () => {
  show('/curriculum/quality-demo?view=feedbacks&classification=review&response=1');
  await screen.findByLabelText('Ticket status');
  expect(feedbackApi.qualityTicketDetail).toHaveBeenCalledWith(1);
  expect(feedbackApi.response).toHaveBeenCalledWith(1);
  expect(feedbackApi.qualityTickets).not.toHaveBeenCalled();
  expect(feedbackApi.insightsDashboard).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Close Feedback response' }));
  await loaded();
  expect(feedbackApi.insightsDashboard).toHaveBeenCalledWith({ includeForms: true, classificationsOnly: true });
  expect(screen.queryByText('Synthetic Learner Three')).not.toBeInTheDocument();
});

it('renders a bounded response page while searching the full result set', async () => {
  const responses = Array.from({ length: 51 }, (_, index) => ({
    ...rows[0], responseId: index + 1, respondent: `Synthetic respondent ${index + 1}`,
  }));
  vi.mocked(feedbackApi.insightsDashboard).mockResolvedValue({ analytics: {
    ...report, insights: { classification: { total: 51, positive: 0, neutral: 0, negative: 51, unscored: 0, responses } },
  } } as never);
  show();
  await screen.findByText('Page 1 of 2');
  const table = within(screen.getByRole('region', { name: 'Feedback responses table' }));
  expect(table.getAllByRole('row')).toHaveLength(51);
  expect(table.queryByText('Synthetic respondent 1')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  expect(table.getByText('Synthetic respondent 1')).toBeInTheDocument();
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Synthetic respondent 51' } });
  expect(table.getByText('Synthetic respondent 51')).toBeInTheDocument();
  expect(table.queryByText('Synthetic respondent 1')).not.toBeInTheDocument();
});

it('returns from a pasted ticket to its filtered Quality list on browser Back', async () => {
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=feedbacks&scope=open&response=1']}>
    <HistoryControls /><FeedbacksPage />
  </MemoryRouter>);
  await screen.findByLabelText('Ticket status');
  expect(feedbackApi.insightsDashboard).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Browser back'));
  await loaded();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.getByTestId('url').textContent).toBe('?view=feedbacks&scope=open');
});

it('restores the ticket list and private search after Back, protecting a draft first', async () => {
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  render(<MemoryRouter initialEntries={['/curriculum/quality-demo?view=feedbacks']}>
    <HistoryControls /><FeedbacksPage />
  </MemoryRouter>);
  await loaded();
  fireEvent.click(screen.getByRole('button', { name: /Open tickets/ }));
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Synthetic Learner One' } });
  const panel = await openTicket();
  expect(screen.getByTestId('url')).toHaveTextContent('scope=open&response=1');
  expect(screen.getByTestId('url')).not.toHaveTextContent('Synthetic');
  fireEvent.change(await within(panel).findByLabelText('New internal note'), { target: { value: 'Synthetic draft' } });
  fireEvent.click(screen.getByText('Browser back'));
  expect(within(panel).getByLabelText('New internal note')).toHaveValue('Synthetic draft');
  fireEvent.click(screen.getByText('Browser back'));
  expect(confirm).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByRole('searchbox')).toHaveValue('Synthetic Learner One');
  expect(screen.getByTestId('url')).toHaveTextContent('?view=feedbacks&scope=open');
  expect(feedbackApi.insightsDashboard).toHaveBeenCalledTimes(1);
  expect(feedbackApi.qualityTickets).toHaveBeenCalledTimes(1);
});

it('requests only ticket states for the selected classification and reuses the ones already read', async () => {
  show('/curriculum/quality-demo?view=feedbacks&classification=neutral');
  await waitFor(() => expect(feedbackApi.qualityTickets).toHaveBeenCalledWith([2]));
  expect(await screen.findByRole('link', { name: 'KBC-2' })).toHaveAttribute('href',
    '/curriculum/quality-demo?view=feedbacks&classification=neutral&response=2');
  fireEvent.click(screen.getByRole('button', { name: /^Needs review/ }));
  await loaded();
  expect(feedbackApi.qualityTickets).toHaveBeenLastCalledWith([1]);
  fireEvent.click(screen.getByRole('button', { name: /^Neutral 1$/ }));
  expect(feedbackApi.qualityTickets).toHaveBeenCalledTimes(2);
});

it('blocks a native history traversal before a dirty ticket is unmounted and replays it only on confirmation', async () => {
  const navigation = Object.assign(new EventTarget(), { currentEntry: { index: 3 } });
  vi.stubGlobal('navigation', navigation);
  const go = vi.spyOn(window.history, 'go').mockImplementation(() => {});
  const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  const back = () => Object.assign(new Event('navigate', { cancelable: true }), {
    navigationType: 'traverse', destination: { sameDocument: true, index: 2 },
  });
  try {
    show(); await loaded();
    const panel = await openTicket();
    const note = await within(panel).findByLabelText('New internal note');
    fireEvent.change(note, { target: { value: 'Keep until confirmed' } });
    const attempt = back();
    act(() => { navigation.dispatchEvent(attempt); });
    expect(attempt.defaultPrevented).toBe(true);
    expect(go).not.toHaveBeenCalled();
    expect(note).toHaveValue('Keep until confirmed');
    act(() => { navigation.dispatchEvent(back()); });
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(go).toHaveBeenCalledExactlyOnceWith(-1);
  } finally {
    vi.unstubAllGlobals();
  }
});
