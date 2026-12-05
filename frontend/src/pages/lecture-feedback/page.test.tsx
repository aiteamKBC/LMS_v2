import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { lecturePublicFeedbackApi, type PublicLectureFeedback } from '@/api/lecturePublicFeedback';
import PublicLectureFeedbackPage from './page';

vi.mock('@/api/lecturePublicFeedback', () => ({ lecturePublicFeedbackApi: {
  read: vi.fn(), discover: vi.fn(), save: vi.fn(), uploadPhoto: vi.fn(), removePhoto: vi.fn(), loadPhoto: vi.fn(),
} }));
vi.mock('@/features/feedback/FormRenderer', () => ({
  FeedbackFormExperience: ({ onSubmit, onChange }: { onSubmit: () => void; onChange: (id: number, value: number) => void }) => <>
    <button onClick={() => onChange(11, 5)}>Set rating</button>
    <button onClick={onSubmit}>Submit feedback</button>
  </>,
  FormRenderer: () => <p>Saved answers</p>,
}));

const data: PublicLectureFeedback = {
  lecture: { title: 'Synthetic Risk Session 11', moduleName: 'Risk', startsAt: '2026-12-04T09:00:00Z' },
  learner: { name: 'Synthetic Learner' },
  form: { id: 1, title: 'Live Sessions Feedback', description: '', instructions: '',
    allowSaveContinue: true, allowEditAfterSubmission: false,
    sections: [{ title: 'Teaching', icon: '', description: '', questions: [{ id: 11, type: 'rating', text: 'How clear?', required: true, helpText: '', config: {} }] }],
    response: { id: null, status: 'not_started', answers: { '11': 4 }, submittedAt: null },
  },
};

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, '', '/lecture-feedback');
  vi.mocked(lecturePublicFeedbackApi.read).mockResolvedValue(data);
  vi.mocked(lecturePublicFeedbackApi.save).mockResolvedValue({ response: {
    id: 21, status: 'completed', submittedAt: '2026-12-05T10:00:00Z',
  } });
});
afterEach(cleanup);

it('opens the emailed lecture directly, removes the fragment, and keeps the token for reload', async () => {
  window.history.replaceState(null, '', '/lecture-feedback#token=personal.synthetic-token');
  const view = render(<PublicLectureFeedbackPage />);
  expect(await screen.findByText('Synthetic Risk Session 11')).toBeInTheDocument();
  expect(lecturePublicFeedbackApi.read).toHaveBeenCalledWith('personal.synthetic-token', '');
  expect(lecturePublicFeedbackApi.discover).not.toHaveBeenCalled();
  expect(screen.queryByLabelText('Aptem or LMS email')).not.toBeInTheDocument();
  expect(screen.queryByText('Use a different email')).not.toBeInTheDocument();
  expect(window.location.hash).toBe('');
  expect(window.history.state.lectureFeedbackToken).toBe('personal.synthetic-token');
  view.unmount();
  render(<PublicLectureFeedbackPage />);
  expect(await screen.findByText('Synthetic Risk Session 11')).toBeInTheDocument();
  expect(lecturePublicFeedbackApi.read).toHaveBeenCalledTimes(2);
});

it('submits the personal token and edited answers without asking for an email', async () => {
  window.history.replaceState(null, '', '/lecture-feedback#token=personal.synthetic-token');
  render(<PublicLectureFeedbackPage />);
  await screen.findByText('Synthetic Risk Session 11');
  await userEvent.click(screen.getByRole('button', { name: 'Set rating' }));
  await userEvent.click(screen.getByRole('button', { name: 'Submit feedback' }));
  expect(lecturePublicFeedbackApi.save).toHaveBeenCalledWith('personal.synthetic-token', '', { '11': 5 }, true);
  expect(await screen.findByText('Your feedback has been submitted. Your answers are shown below.')).toBeInTheDocument();
});

it('changes learner when a second email link opens in the same tab', async () => {
  window.history.replaceState(null, '', '/lecture-feedback#token=personal.first');
  render(<PublicLectureFeedbackPage />);
  await screen.findByText('Synthetic Risk Session 11');
  vi.mocked(lecturePublicFeedbackApi.read).mockResolvedValueOnce({ ...data,
    learner: { name: 'Another Synthetic Learner' }, lecture: { ...data.lecture, title: 'Another assigned lecture' },
  });
  await act(async () => {
    window.history.replaceState(null, '', '/lecture-feedback#token=personal.second');
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  });
  expect(await screen.findByText('Another assigned lecture')).toBeInTheDocument();
  expect(screen.queryByText('Synthetic Risk Session 11')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Submit feedback' }));
  expect(lecturePublicFeedbackApi.save).toHaveBeenCalledWith('personal.second', '', { '11': 4 }, true);
  expect(window.history.state.lectureFeedbackToken).toBe('personal.second');
});

it('shows an expired link error without discovering another lecture and allows retry', async () => {
  window.history.replaceState(null, '', '/lecture-feedback#token=personal.expired');
  vi.mocked(lecturePublicFeedbackApi.read).mockRejectedValueOnce(new Error('This feedback link has expired.'));
  render(<PublicLectureFeedbackPage />);
  expect(await screen.findByRole('alert')).toHaveTextContent('This feedback link has expired.');
  expect(screen.queryByLabelText('Aptem or LMS email')).not.toBeInTheDocument();
  expect(lecturePublicFeedbackApi.discover).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('Synthetic Risk Session 11')).toBeInTheDocument();
  expect(lecturePublicFeedbackApi.read).toHaveBeenLastCalledWith('personal.expired', '');
});

it('does not apply a previous learner save result to a newly opened personal link', async () => {
  window.history.replaceState(null, '', '/lecture-feedback#token=personal.first');
  let finishSave!: (value: Awaited<ReturnType<typeof lecturePublicFeedbackApi.save>>) => void;
  vi.mocked(lecturePublicFeedbackApi.save).mockReturnValueOnce(new Promise(resolve => { finishSave = resolve; }));
  render(<PublicLectureFeedbackPage />);
  await screen.findByText('Synthetic Risk Session 11');
  await userEvent.click(screen.getByRole('button', { name: 'Submit feedback' }));
  vi.mocked(lecturePublicFeedbackApi.read).mockResolvedValueOnce({ ...data,
    lecture: { ...data.lecture, title: 'Next learner lecture' },
  });
  await act(async () => {
    window.history.replaceState(null, '', '/lecture-feedback#token=personal.next');
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  });
  await screen.findByText('Next learner lecture');
  await act(async () => { finishSave({ response: { id: 99, status: 'completed', submittedAt: '2026-12-05T10:00:00Z' } }); });
  expect(screen.getByRole('button', { name: 'Submit feedback' })).toBeEnabled();
  expect(screen.queryByText('Saved answers')).not.toBeInTheDocument();
});

it('retains edited answers after a failed save', async () => {
  window.history.replaceState(null, '', '/lecture-feedback#token=personal.synthetic-token');
  vi.mocked(lecturePublicFeedbackApi.save).mockRejectedValueOnce(new Error('Save unavailable.'));
  render(<PublicLectureFeedbackPage />);
  await screen.findByText('Synthetic Risk Session 11');
  await userEvent.click(screen.getByRole('button', { name: 'Set rating' }));
  await userEvent.click(screen.getByRole('button', { name: 'Submit feedback' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Save unavailable.');
  await userEvent.click(screen.getByRole('button', { name: 'Submit feedback' }));
  expect(lecturePublicFeedbackApi.save).toHaveBeenLastCalledWith('personal.synthetic-token', '', { '11': 5 }, true);
});

it('reopens completed feedback as read only', async () => {
  window.history.replaceState(null, '', '/lecture-feedback#token=personal.synthetic-token');
  vi.mocked(lecturePublicFeedbackApi.read).mockResolvedValue({ ...data, form: {
    ...data.form, response: { ...data.form.response, id: 21, status: 'completed' },
  } });
  render(<PublicLectureFeedbackPage />);
  expect(await screen.findByText('Saved answers')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Submit feedback' })).not.toBeInTheDocument();
});

it('preserves the shared QR email discovery flow when there is no personal link', async () => {
  vi.mocked(lecturePublicFeedbackApi.discover).mockResolvedValue({ token: 'shared-lecture-token' });
  render(<PublicLectureFeedbackPage />);
  await userEvent.type(screen.getByLabelText('Aptem or LMS email'), 'learner@example.test');
  await userEvent.click(screen.getByRole('button', { name: 'Open feedback' }));
  expect(await screen.findByText('Synthetic Risk Session 11')).toBeInTheDocument();
  expect(lecturePublicFeedbackApi.discover).toHaveBeenCalledWith('learner@example.test');
  expect(lecturePublicFeedbackApi.read).toHaveBeenCalledWith('shared-lecture-token', 'learner@example.test');
  await userEvent.click(screen.getByRole('button', { name: 'Use a different email' }));
  await waitFor(() => expect(screen.getByLabelText('Aptem or LMS email')).toHaveValue(''));
});
