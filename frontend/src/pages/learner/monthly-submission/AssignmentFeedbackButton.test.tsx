import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { SubmissionAttempt } from '@/api/assignmentAttempts';
import { readLearnerJson } from '@/api/learnerRead';
import { AssignmentDetailsCard } from './AssignmentDetailsCard';
import { AssignmentSubmissions } from './AssignmentSubmissions';
import type { AssignmentMonth, MonthlyAssignmentRow } from './model';

vi.mock('@/api/learnerRead', () => ({ readLearnerJson: vi.fn() }));
vi.mock('@/features/coach/case-file/hooks/CaseFileSession', () => ({ useCaseFileSession: () => null }));
vi.mock('./AssignmentDownload', () => ({ AssignmentDownload: () => <button>Download report (PDF)</button> }));
vi.mock('./AssignmentAttachment', () => ({ AssignmentAttachment: () => null }));

const attempts: SubmissionAttempt[] = [
  { number: 1, status: 'referred', submittedAt: '2026-11-01T10:00:00Z', reviewedAt: '2026-11-02T10:00:00Z', reviewedBy: 'Test coach', coachFeedback: 'Add an example to your answer.', answer: 'First answer' },
  { number: 2, status: 'accepted', submittedAt: '2026-11-03T10:00:00Z', reviewedAt: '2026-11-04T10:00:00Z', reviewedBy: 'Test coach', coachFeedback: '<h3>Overall feedback</h3><p>Clear supporting examples.</p>', answer: 'Revised answer' },
];
const assignment = { id: 'assignment-a', title: 'Sample assignment', status: 'accepted', submitted: true, submissionCount: 2, action: 'View submission',
  marking: { status: 'accepted', feedback: 'Saved marking feedback.', reviewedBy: 'Test coach', reviewedAt: null } } as MonthlyAssignmentRow;
const group = { month: '2026-11', label: 'November 2026', topics: [], planAssignments: [], assignments: [assignment], submitted: 1 } as AssignmentMonth;
function card(row = assignment, kind: 'commercial' | 'apprenticeship' = 'apprenticeship') {
  return <MemoryRouter><AssignmentDetailsCard assignment={row} group={group} kind={kind} learnerId="test-learner" /></MemoryRouter>;
}
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(readLearnerJson).mockResolvedValue({ submission: { submissionAttempts: attempts } });
});

describe('monthly assignment feedback dialogs', () => {
  it.each(['commercial', 'apprenticeship'] as const)('opens latest and historical feedback separately for %s, without additional reads', async kind => {
    const user = userEvent.setup();
    render(card(assignment, kind));
    await screen.findByRole('article', { name: 'Submission 2' });
    expect(screen.queryByText('Clear supporting examples.')).not.toBeInTheDocument();
    expect(screen.queryByText('Add an example to your answer.')).not.toBeInTheDocument();
    const latestButton = screen.getAllByRole('button', { name: 'Feedback' })[0];
    await user.click(latestButton);
    const latest = screen.getByRole('dialog', { name: 'Feedback · Submission 2' });
    expect(within(latest).getByText('Clear supporting examples.')).toBeVisible();
    expect(within(latest).getByText('Reviewed by Test coach')).toBeVisible();
    expect(within(latest).queryByText('Add an example to your answer.')).not.toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(latestButton).toHaveFocus();
    await user.click(within(screen.getByRole('article', { name: 'Submission 1' })).getByRole('button', { name: 'Feedback' }));
    expect(within(screen.getByRole('dialog', { name: 'Feedback · Submission 1' })).getByText('Add an example to your answer.')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Close feedback' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(readLearnerJson).toHaveBeenCalledTimes(1);
    expect(vi.mocked(readLearnerJson).mock.calls[0][0]).toContain(`learnerKind=${kind}`);
    expect(screen.getAllByRole('button', { name: 'Download report (PDF)' })).toHaveLength(2);
  });

  it('shows the full saved marking in a dialog when no attempt history exists', async () => {
    vi.mocked(readLearnerJson).mockResolvedValue({ submission: { submissionAttempts: [] } });
    render(card());
    const button = screen.getByRole('button', { name: 'Feedback' });
    await waitFor(() => expect(button).toBeEnabled());
    expect(screen.queryByText('Saved marking feedback.')).not.toBeInTheDocument();
    fireEvent.click(button);
    expect(within(screen.getByRole('dialog')).getByText('Saved marking feedback.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'View full feedback' })).not.toBeInTheDocument();
  });

  it('shows a pending review message without falling back to an older attempt', async () => {
    vi.mocked(readLearnerJson).mockResolvedValue({ submission: { submissionAttempts: [attempts[0], { ...attempts[1], status: 'submitted_for_tutor_review', coachFeedback: '', reviewedBy: '', reviewedAt: null }] } });
    render(card({ ...assignment, status: 'submitted_for_tutor_review' }));
    await screen.findByRole('article', { name: 'Submission 2' });
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Feedback' })[0]).toBeEnabled());
    fireEvent.click(screen.getAllByRole('button', { name: 'Feedback' })[0]);
    expect(screen.getByText('Awaiting coach review. Feedback will appear here once reviewed.')).toBeVisible();
    expect(within(screen.getByRole('dialog')).queryByText('Add an example to your answer.')).not.toBeInTheDocument();
  });

  it('closes feedback when the selected assignment changes', async () => {
    const view = render(card());
    await screen.findByRole('article', { name: 'Submission 2' });
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Feedback' })[0]).toBeEnabled());
    fireEvent.click(screen.getAllByRole('button', { name: 'Feedback' })[0]);
    expect(screen.getByRole('dialog')).toBeVisible();
    view.rerender(card({ ...assignment, id: 'assignment-b', status: 'todo', submissionCount: 0 }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByText('Clear supporting examples.')).not.toBeInTheDocument();
  });

  it('preserves inline feedback for the coach case-file consumer', async () => {
    render(<AssignmentSubmissions kind="apprenticeship" learnerId="test-learner" activityId="assignment-a" status="accepted" />);
    expect(await screen.findByText('Clear supporting examples.')).toBeVisible();
    expect(screen.getByText('Add an example to your answer.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Feedback' })).not.toBeInTheDocument();
  });
});
