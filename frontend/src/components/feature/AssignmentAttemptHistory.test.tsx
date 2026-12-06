import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { SubmissionAttempt } from '@/api/assignmentAttempts';
import { AssignmentAttemptHistory } from './AssignmentAttemptHistory';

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
