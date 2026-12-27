import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import Swal from 'sweetalert2';
import { feedbackApi, type FeedbackForm } from '@/api/feedback';
import { FEEDBACK_TYPE_LABELS } from './feedbackDashboardData';
import { FormBuilder } from './FormBuilder';

vi.mock('@/api/feedback', () => ({ feedbackApi: { createForm: vi.fn(), getForm: vi.fn(), updateForm: vi.fn(), qrPublication: vi.fn(), setQrPublication: vi.fn() } }));
vi.mock('sweetalert2', () => ({ default: { fire: vi.fn() } }));
afterEach(cleanup);
beforeEach(() => { vi.resetAllMocks(); vi.mocked(feedbackApi.qrPublication).mockResolvedValue({ publication: null }); });

it.each(Object.entries(FEEDBACK_TYPE_LABELS))('shows one shared QR for %s', async (formType, label) => {
  const form = { id: 9, title: 'Example feedback', version: 1, formType, structureLocked: true, sections: [] } as FeedbackForm;
  vi.mocked(feedbackApi.getForm).mockResolvedValue({ form });
  render(<MemoryRouter initialEntries={['/forms/9/edit']}><Routes><Route path="/forms/:formId/edit" element={<FormBuilder />} /></Routes></MemoryRouter>);
  const lecture = formType === 'post_lecture';
  const card = await screen.findByRole('region', { name: lecture ? 'One Live Sessions Feedback QR' : `${label} QR` });
  expect(within(card).getByText(`${window.location.origin}${lecture ? '/lecture-feedback' : `/feedback/assigned/${formType}`}`)).toBeInTheDocument();
  expect(screen.queryByRole('region', { name: `${label} assignment QR` })).not.toBeInTheDocument();
});

it('lets staff select a published form for its shared QR', async () => {
  const form = { id: 9, title: 'Module survey', formType: 'end_module', status: 'published', isCurrent: true, sections: [] } as FeedbackForm;
  vi.mocked(feedbackApi.getForm).mockResolvedValue({ form });
  vi.mocked(feedbackApi.setQrPublication).mockResolvedValue({ publication: { formId: 9, title: form.title, available: true } });
  render(<MemoryRouter initialEntries={['/forms/9/edit']}><Routes><Route path="/forms/:formId/edit" element={<FormBuilder />} /></Routes></MemoryRouter>);
  await userEvent.click(await screen.findByRole('button', { name: 'Use this form for the QR' }));
  expect(feedbackApi.setQrPublication).toHaveBeenCalledWith(9, true);
  expect(await screen.findByRole('button', { name: 'Remove from QR' })).toBeInTheDocument();
});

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
  render(<MemoryRouter initialEntries={['/forms/9/edit']}><Routes><Route path="/forms/:formId/edit" element={<FormBuilder />} /></Routes></MemoryRouter>);
  expect(await screen.findByDisplayValue('Book now')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Link text'), { target: { value: 'New label' } });
  await userEvent.click(screen.getByRole('button', { name: 'Save draft' }));
  await waitFor(() => expect(feedbackApi.updateForm).toHaveBeenCalled());
  expect(vi.mocked(feedbackApi.updateForm).mock.calls[0][1].sections?.[0].questions[0]).toEqual({ ...form.sections![0].questions[0], config: { ...form.sections![0].questions[0].config, linkLabel: 'New label' } });
});
