import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { coachFetch } from '@/lib/coachFetch';
import { ReviewedFeedbackPanel } from './ReviewedFeedbackPanel';

vi.mock('@/lib/coachFetch', () => ({ coachFetch: vi.fn() }));

const setup = () => {
  const onSaved = vi.fn().mockResolvedValue(undefined);
  render(<ReviewedFeedbackPanel endpoint="/coach_api/coach/marking-queue/s1" feedback="Old text" revision="r1"
    history={[{ editedAt: '2026-12-30T09:00:00Z', editedBy: 'Example Coach', reason: 'feedback_edited', previousFeedback: 'First text' }]}
    decisionLabel="Accepted" reviewedBy="Example Coach" onSaved={onSaved} onChangeDecision={vi.fn()} />);
  return onSaved;
};
const edit = (value: string) => {
  fireEvent.click(screen.getByRole('button', { name: 'Edit feedback' }));
  fireEvent.change(screen.getByPlaceholderText('Write clear, actionable feedback for the learner…'), { target: { value } });
};

describe('ReviewedFeedbackPanel', () => {
  beforeEach(() => vi.mocked(coachFetch).mockReset());

  it('saves only the text, with the revision it was opened at', async () => {
    vi.mocked(coachFetch).mockResolvedValue(new Response(JSON.stringify({ coachFeedback: 'New text' })));
    const onSaved = setup();
    expect(screen.getByText('First text')).toBeInTheDocument();
    edit('New text');
    fireEvent.click(screen.getByRole('button', { name: 'Save feedback changes' }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith('New text'));
    expect(JSON.parse(String(vi.mocked(coachFetch).mock.calls[0][1]?.body)))
      .toEqual({ action: 'edit_feedback', feedback: 'New text', revision: 'r1' });
    expect(await screen.findByText('Feedback updated')).toBeInTheDocument();
  });

  it('keeps the draft open when the save is refused', async () => {
    vi.mocked(coachFetch).mockResolvedValue(new Response(JSON.stringify({ detail: 'This feedback changed.' }), { status: 409 }));
    const onSaved = setup();
    edit('New text');
    fireEvent.click(screen.getByRole('button', { name: 'Save feedback changes' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('This feedback changed.');
    expect(screen.getByPlaceholderText('Write clear, actionable feedback for the learner…')).toHaveValue('New text');
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('cancels without saving', () => {
    setup();
    edit('New text');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByText('Old text')).toBeInTheDocument();
    expect(coachFetch).not.toHaveBeenCalled();
  });
});
