import type { ReactNode } from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { feedbackApi, type FeedbackForm } from '@/api/feedback';
import FeedbackPreviewPage from './page';

vi.mock('@/api/feedback', () => ({ feedbackApi: { getForm: vi.fn(), saveResponse: vi.fn() } }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock('@/hooks/useOperatorIdentity', () => ({ useOperatorIdentity: () => ({ name: 'Synthetic reviewer', role: 'staff' }) }));
afterEach(cleanup);

it('shows the selected form and its questions read-only without any submission action', async () => {
  vi.mocked(feedbackApi.getForm).mockResolvedValue({ form: {
    id: 5, title: 'Online Event Feedback example', description: 'Synthetic form',
    sections: [{ id: 1, title: 'Your experience', description: '', icon: 'ri-star-line',
      questions: [{ id: 9, type: 'long_text', text: 'What did you enjoy?', required: true, helpText: '', config: {} }] }],
  } as FeedbackForm });
  render(<MemoryRouter initialEntries={['/engagement/reports/feedback/forms/5/preview']}><Routes>
    <Route path="/engagement/reports/feedback/forms/:formId/preview" element={<FeedbackPreviewPage />} />
  </Routes></MemoryRouter>);
  expect(await screen.findByRole('heading', { name: 'Online Event Feedback example' })).toBeInTheDocument();
  expect(feedbackApi.getForm).toHaveBeenCalledExactlyOnceWith(5);
  expect(screen.getByText('What did you enjoy?')).toBeInTheDocument();
  expect(screen.getByRole('textbox')).toBeDisabled();
  expect(screen.queryByRole('button', { name: /submit|send/i })).not.toBeInTheDocument();
  expect(feedbackApi.saveResponse).not.toHaveBeenCalled();
});

it('lets staff try the conditional link without saving a response', async () => {
  vi.mocked(feedbackApi.getForm).mockResolvedValue({ form: {
    id: 5, title: 'Next steps', sections: [{ title: 'Booking', description: '', questions: [{
      id: 7, type: 'yes_no_link', text: 'Book an information session?', required: true, helpText: '',
      config: { linkLabel: 'Choose a time', linkUrl: 'https://example.com/book' },
    }] }],
  } as FeedbackForm });
  render(<MemoryRouter initialEntries={['/forms/5/preview']}><Routes>
    <Route path="/forms/:formId/preview" element={<FeedbackPreviewPage />} />
  </Routes></MemoryRouter>);
  await userEvent.click(await screen.findByRole('radio', { name: 'Yes' }));
  expect(screen.getByRole('link', { name: 'Choose a time' })).toHaveAttribute('href', 'https://example.com/book');
  await userEvent.click(screen.getByRole('radio', { name: 'No' }));
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
  expect(feedbackApi.saveResponse).not.toHaveBeenCalled();
});

it('returns to Forms when a preview is opened from a pasted URL', async () => {
  vi.mocked(feedbackApi.getForm).mockResolvedValue({ form: { id: 5, title: 'Direct preview', sections: [] } as unknown as FeedbackForm });
  render(<MemoryRouter initialEntries={['/engagement/reports/feedback/forms/5/preview']}><Routes>
    <Route path="/engagement/reports/feedback/forms/:formId/preview" element={<FeedbackPreviewPage />} />
    <Route path="/engagement/reports/feedback" element={<p>Feedback forms list</p>} />
  </Routes></MemoryRouter>);
  await userEvent.click(await screen.findByRole('button', { name: /Back/ }));
  expect(screen.getByText('Feedback forms list')).toBeInTheDocument();
});
