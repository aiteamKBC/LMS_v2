import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { feedbackApi, type FeedbackDashboardReport } from '@/api/feedback';
import { ReviewList } from './FeedbackDashboard';

vi.mock('@/api/feedback', () => ({ feedbackApi: {
  qualityTickets: vi.fn(), createQualityTicket: vi.fn(), qualityTicketStatus: vi.fn(),
} }));

const row = (responseId: number) => ({
  responseId, respondent: `Synthetic respondent ${responseId}`, classification: 'negative', score: 20, formId: 10,
  formTitle: 'Session Feedback', formType: 'post_lecture', version: 1, scoredQuestions: 2,
  submittedAt: '2026-11-28T10:00:00Z', contextTitle: 'Synthetic Session', groupName: 'Group A',
});
const report = { insights: { classification: { responses: [row(1), row(2), row(3)] } } } as unknown as FeedbackDashboardReport;

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(feedbackApi.qualityTickets).mockResolvedValue({ automationReady: true, tickets: {
    '1': { id: 't1', publicId: 'KBC-1', status: 'Open', assignedTo: '', assignedAccountId: null, notesCount: 0, lastUpdate: null, version: 'a'.repeat(64), syncPending: false },
  } });
});
afterEach(() => cleanup());

describe('Insights review list', () => {
  it('only reads ticket states in one batched request and never creates tickets', async () => {
    render(<ReviewList report={report} active onViewResponse={() => {}} />);
    expect(await screen.findByText('Quality ticket: Open')).toBeInTheDocument();
    expect(screen.getAllByText('No Quality ticket yet')).toHaveLength(2);
    expect(feedbackApi.qualityTickets).toHaveBeenCalledTimes(1);
    expect(feedbackApi.qualityTickets).toHaveBeenCalledWith([1, 2, 3]);
    expect(feedbackApi.createQualityTicket).not.toHaveBeenCalled();
    expect(feedbackApi.qualityTicketStatus).not.toHaveBeenCalled();
  });

  it('does not read anything while the Insights tab is inactive', async () => {
    render(<ReviewList report={report} active={false} onViewResponse={() => {}} />);
    await waitFor(() => expect(feedbackApi.qualityTickets).not.toHaveBeenCalled());
    expect(feedbackApi.createQualityTicket).not.toHaveBeenCalled();
  });
});
