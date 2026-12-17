import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import Swal from 'sweetalert2';
import { feedbackApi, type FeedbackForm } from '@/api/feedback';
import { FormBuilder } from './FormBuilder';

vi.mock('@/api/feedback', () => ({ feedbackApi: { createForm: vi.fn(), getForm: vi.fn(), updateForm: vi.fn(), qrPublication: vi.fn() } }));
vi.mock('sweetalert2', () => ({ default: { fire: vi.fn() } }));
afterEach(cleanup);
beforeEach(() => vi.resetAllMocks());

async function configureLink() {
  fireEvent.change(screen.getByRole('combobox', { name: 'Question 1 type' }), { target: { value: 'yes_no_link' } });
  fireEvent.change(screen.getByLabelText('Question text'), { target: { value: 'Book a session?' } });
  fireEvent.change(screen.getByLabelText('Link text'), { target: { value: 'Choose a time' } });
  fireEvent.change(screen.getByLabelText('Link URL'), { target: { value: 'https://example.com/book' } });
}

it('adds the question type, previews its conditional link, and saves its configuration', async () => {
  vi.mocked(feedbackApi.createForm).mockResolvedValue({ form: { id: 9, version: 1 } as FeedbackForm });
  render(<MemoryRouter><FormBuilder /></MemoryRouter>);
  await configureLink();
  expect(screen.queryByRole('link', { name: 'Choose a time' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('radio', { name: 'Yes' }));
  expect(screen.getByRole('link', { name: 'Choose a time' })).toHaveAttribute('href', 'https://example.com/book');
  await userEvent.click(screen.getByRole('radio', { name: 'No' }));
  expect(screen.queryByRole('link', { name: 'Choose a time' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
  await userEvent.click(screen.getByRole('radio', { name: 'Yes' }));
  expect(screen.getByRole('link', { name: 'Choose a time' })).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() => expect(feedbackApi.createForm).toHaveBeenCalledOnce());
  expect(vi.mocked(feedbackApi.createForm).mock.calls[0][0].sections[0].questions[0]).toMatchObject({
    type: 'yes_no_link', text: 'Book a session?', config: { linkLabel: 'Choose a time', linkUrl: 'https://example.com/book' },
  });
});

it('rejects missing link text and unsafe URLs without saving the form', async () => {
  render(<MemoryRouter><FormBuilder /></MemoryRouter>);
  await configureLink();
  for (const [label, value] of [['Link URL', 'javascript:alert(1)'], ['Link URL', 'https://example.com/book'], ['Link text', '']]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
    if (value === 'https://example.com/book') continue;
    await userEvent.click(screen.getByRole('button', { name: 'Save draft' }));
    await waitFor(() => expect(Swal.fire).toHaveBeenCalledWith(expect.objectContaining({ icon: 'error', title: 'Could not save form' })));
  }
  expect(feedbackApi.createForm).not.toHaveBeenCalled();
});

it('loads an existing link question and preserves its scores and unrelated settings while editing the label', async () => {
  const form: Partial<FeedbackForm> = { id: 9, title: 'Feedback', formType: 'general', version: 1, structureLocked: false,
    sections: [{ title: 'Next steps', description: '', questions: [{ id: 7, type: 'yes_no_link', text: 'Book?', helpText: 'Optional meeting', required: true,
      config: { linkLabel: 'Book now', linkUrl: 'https://example.com/book', analytics: { scoring: 'options', optionScores: { yes: 100, no: 0 }, includeInOverall: false } } }] }],
  };
  vi.mocked(feedbackApi.getForm).mockResolvedValue({ form: form as FeedbackForm });
  vi.mocked(feedbackApi.updateForm).mockResolvedValue({ form: form as FeedbackForm });
  vi.mocked(feedbackApi.qrPublication).mockResolvedValue({ publication: null });
  function SavedForm() {
    const { state } = useLocation();
    return <output>{state?.fromFeedback ? 'Return to filtered forms' : 'Direct link'}</output>;
  }
  render(<MemoryRouter initialEntries={[{ pathname: '/forms/9/edit', state: { fromFeedback: true } }]}>
    <Routes>
      <Route path="/forms/:formId/edit" element={<FormBuilder />} />
      <Route path="/engagement/reports/feedback/forms/9/edit" element={<SavedForm />} />
    </Routes>
  </MemoryRouter>);
  expect(await screen.findByDisplayValue('Book now')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Link text'), { target: { value: 'New label' } });
  await userEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() => expect(feedbackApi.updateForm).toHaveBeenCalled());
  expect(await screen.findByText('Return to filtered forms')).toBeInTheDocument();
  expect(feedbackApi.qrPublication).toHaveBeenCalledWith(9);
  expect(vi.mocked(feedbackApi.updateForm).mock.calls[0][1].sections?.[0].questions[0]).toEqual({ ...form.sections![0].questions[0], config: { ...form.sections![0].questions[0].config, linkLabel: 'New label' } });
});
