import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { eventFeedbackApi, type PublicEventFeedback as PublicData } from '@/api/eventFeedback';
import { PublicEventFeedback } from './PublicEventFeedback';

vi.mock('@/api/eventFeedback', () => ({ eventFeedbackApi: { publicAccess: vi.fn(), savePublicResponse: vi.fn() } }));
vi.mock('./FormRenderer', () => ({ FeedbackFormExperience: ({ onSubmit }: { onSubmit: () => void }) => <button onClick={onSubmit}>Submit feedback</button> }));
const data: PublicData = {
  formType: 'attendee_feedback', event: { id: 1, title: 'Workshop feedback', date: '', location: '' },
  recipient: { name: 'Guest' }, expiresAt: '2026-12-30T12:00:00Z',
  forms: [{ id: 1, title: 'Workshop feedback', description: '', instructions: '', allowSaveContinue: true,
    allowEditAfterSubmission: false, sections: [], response: { id: null, status: 'not_started', answers: {}, submittedAt: null } }],
};
afterEach(cleanup);
beforeEach(() => { vi.resetAllMocks(); vi.mocked(eventFeedbackApi.publicAccess).mockResolvedValue(data); });

it('opens independent feedback and submits through the private guest link', async () => {
  vi.mocked(eventFeedbackApi.savePublicResponse).mockResolvedValue({ response: { id: 8, status: 'completed', submittedAt: '2026-11-30T12:00:00Z' } });
  render(<PublicEventFeedback token="synthetic-token" />);
  expect(await screen.findByText('Online Event Feedback')).toBeInTheDocument();
  expect(screen.queryByText('Post-event feedback')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Submit feedback' }));
  expect(await screen.findByText('Thank you. Your feedback has been submitted.')).toBeInTheDocument();
  expect(eventFeedbackApi.savePublicResponse).toHaveBeenCalledWith('synthetic-token', 1, {}, true);
});

it('preserves the existing post-event presentation', async () => {
  vi.mocked(eventFeedbackApi.publicAccess).mockResolvedValue({ ...data, formType: undefined });
  render(<PublicEventFeedback token="event-token" />);
  expect(await screen.findByText('Post-event feedback')).toBeInTheDocument();
});
