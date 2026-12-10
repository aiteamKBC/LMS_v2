import type { SubmissionAttempt } from '@/api/assignmentAttempts';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { AssignmentAttemptHistory } from './AssignmentAttemptHistory';

afterEach(cleanup);
const previous = { number: 1, status: 'rejected', answer: 'First answer', coachFeedback: 'Revise the evidence', reviewedBy: 'Coach', reviewedAt: null, submittedAt: null };

it.each(['submitted_for_tutor_review', 'accepted'])('keeps the rejection alongside the %s attempt', status => {
  render(<AssignmentAttemptHistory attempts={[previous, { ...previous, number: 2, status, answer: 'Revised answer', coachFeedback: status === 'accepted' ? 'Accepted feedback' : '', reviewedBy: '' }]} />);
  expect(screen.getByText('Submission history (2 attempts)')).toBeVisible();
  fireEvent.click(screen.getByText('Attempt 1 — Rejected'));
  expect(screen.getByText('First answer')).toBeVisible();
  fireEvent.click(screen.getByText(status === 'accepted' ? 'Attempt 2 — Accepted' : 'Attempt 2 — Awaiting coach review'));
  expect(screen.getByText('Revised answer')).toBeVisible();
  expect(screen.getByText('Revise the evidence')).toBeVisible();
  expect(screen.getByText(status === 'accepted' ? 'Accepted feedback' : 'No feedback recorded yet.')).toBeVisible();
});

it('does not invent an attempt for an empty draft', () => {
  render(<AssignmentAttemptHistory attempts={[]} />);
  expect(screen.queryByRole('region')).toBeNull();
});

describe('assignment submission history', () => {
  it('renders previously saved coach feedback as safe formatted text', () => {
    const attempts: SubmissionAttempt[] = [{
      number: 1,
      status: 'accepted',
      submittedAt: null,
      reviewedAt: null,
      reviewedBy: 'Coach',
      answer: 'Submitted answer',
      coachFeedback: '<b>Overall feedback</b><br>Jack&#x27;s work.<br><script>alert(1)</script>Next paragraph',
    }];

    render(<AssignmentAttemptHistory attempts={attempts} />);
    fireEvent.click(screen.getByText(/Attempt 1/));

    const feedback = screen.getByText('Coach feedback').parentElement!;
    expect(within(feedback).getByText('Overall feedback').tagName).toBe('B');
    expect(feedback).toHaveTextContent("Jack's work.");
    expect(feedback.querySelectorAll('br')).toHaveLength(2);
    expect(feedback).not.toHaveTextContent('<b>');
    expect(feedback).not.toHaveTextContent('&#x27;');
    expect(feedback).not.toHaveTextContent('alert(1)');
    expect(feedback.querySelector('script')).toBeNull();
  });
});
