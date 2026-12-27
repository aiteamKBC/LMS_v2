import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { ReactNode } from 'react';
import { feedbackApi, type FeedbackForm } from '@/api/feedback';
import LearnerFeedbackFormPage from './page';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ isInitialized: true, auth: {
  account: { role: 'learner', subjectType: 'learner', subjectId: 7 },
} }) }));
vi.mock('@/hooks/useMyLearner', () => ({ useResolvedLearner: () => ({ id: '7', kind: 'apprenticeship' }) }));
vi.mock('@/api/feedback', () => ({ feedbackApi: { myForm: vi.fn(), saveResponse: vi.fn() } }));

afterEach(() => vi.useRealTimers());

it('preserves the draft save after submission is blocked by a required answer', async () => {
  const form = {
    id: 83, title: 'Synthetic feedback', formType: 'general', allowSaveContinue: true,
    sections: [{ id: 1, title: 'Feedback', description: '', questions: [
      { id: 12, type: 'long_text', text: 'Optional comment', required: false, config: {} },
      { id: 13, type: 'long_text', text: 'Required comment', required: true, config: {} },
    ] }],
  } as unknown as FeedbackForm;
  vi.mocked(feedbackApi.myForm).mockResolvedValue({ form });
  vi.mocked(feedbackApi.saveResponse).mockResolvedValue({ response: { id: 7, status: 'in_progress', submittedAt: null, updatedAt: '' } });
  render(<MemoryRouter initialEntries={['/learner/feedback/83']}><Routes>
    <Route path="/learner/feedback/:formId" element={<LearnerFeedbackFormPage />} />
  </Routes></MemoryRouter>);

  const comment = await screen.findByRole('textbox', { name: /Optional comment/ });
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  fireEvent.change(comment, { target: { value: 'Keep this draft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
  expect(screen.getByRole('alert')).toHaveTextContent(/required/);
  await act(async () => { await vi.advanceTimersByTimeAsync(700); });
  expect(feedbackApi.saveResponse).toHaveBeenCalledExactlyOnceWith(83, { '12': 'Keep this draft' }, false);
  expect(screen.getByText('All changes saved')).toBeInTheDocument();
});
