import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { PropsWithChildren } from 'react';
import { Link, MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { feedbackApi, type LearnerFeedbackListItem } from '@/api/feedback';
import LearnerFeedbackPage from './page';

const { auth } = vi.hoisted(() => ({ auth: { account: { role: 'learner', subjectType: 'learner', subjectId: 15, learnerType: '' } } }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth, isInitialized: true }) }));
vi.mock('@/hooks/useMyLearner', () => ({ useResolvedLearner: (kind: string, id: string) => ({ kind, id }) }));
vi.mock('@/api/feedback', () => ({ feedbackApi: { myForms: vi.fn(), peekMyForms: vi.fn() } }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: PropsWithChildren) => children }));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.resetAllMocks(); });

function request(id: number, sessionStartsAt: string | null, overrides: Partial<LearnerFeedbackListItem> = {}): LearnerFeedbackListItem {
  return {
    id, title: 'Session feedback', sessionTitle: `Session ${id}`, sessionStartsAt, formType: 'post_lecture',
    status: 'not_started', assignedAt: null, dueDate: null, deliveryId: id, responseId: null,
    description: '', moduleName: '', ...overrides,
  };
}

function actions(region: string) {
  return within(screen.getByRole('region', { name: region }))
    .getAllByRole('button', { name: /^(Start|Continue|View) / })
    .map(button => button.getAttribute('aria-label'));
}

it.each(['commercial', 'apprenticeship', 'preview'])('shows the newest dated requests first for %s', async kind => {
  vi.stubGlobal('AppIcon', () => null);
  const preview = kind === 'preview';
  auth.account = preview
    ? { role: 'admin', subjectType: 'staff', subjectId: 22, learnerType: '' }
    : { role: 'learner', subjectType: 'learner', subjectId: 15, learnerType: kind };
  const path = preview ? '/learner/feedback?learnerId=15&kind=commercial' : '/learner/feedback';
  vi.mocked(feedbackApi.myForms).mockResolvedValue({ forms: [
    request(1, '2026-10-01T12:00:00Z', { status: 'in_progress', assignedAt: '2026-12-25T09:00:00Z' }),
    request(2, null, { dueDate: '2027-01-01' }),
    request(3, '2026-12-12T09:00:00Z', { dueDate: '2026-12-31' }),
    request(4, null, { formType: 'general', title: 'Survey', sessionTitle: '', assignedAt: '2026-12-15T10:00:00Z' }),
    request(5, '2026-12-12T15:00:00Z'),
    request(6, '2026-12-20T12:00:00Z', { status: 'completed' }),
  ] });
  render(<MemoryRouter initialEntries={[path]}><LearnerFeedbackPage /></MemoryRouter>);
  await screen.findByRole('button', { name: 'View Session 6' });
  expect(feedbackApi.myForms).toHaveBeenCalledWith(preview ? '15' : undefined);
  expect(actions('Action needed')).toEqual([
    'Start Survey from action needed', 'Start Session 5 from action needed', 'Start Session 3 from action needed',
  ]);
  expect(actions('All feedback requests')).toEqual([
    'View Session 6', 'Start Survey', 'Start Session 5', 'Start Session 3', 'Continue Session 1', 'Start Session 2',
  ]);

  fireEvent.change(screen.getByRole('textbox', { name: 'Search feedback' }), { target: { value: 'Session' } });
  fireEvent.click(screen.getByRole('button', { name: 'All statuses' }));
  fireEvent.click(screen.getByRole('option', { name: 'Not started' }));
  expect(actions('All feedback requests')).toEqual(['Start Session 5', 'Start Session 3', 'Start Session 2']);
});

it.each([false, true])('shows recent Home results while revalidating on entry (preview=%s)', async preview => {
  vi.stubGlobal('AppIcon', () => null);
  auth.account = preview
    ? { role: 'admin', subjectType: 'staff', subjectId: 22, learnerType: '' }
    : { role: 'learner', subjectType: 'learner', subjectId: 15, learnerType: 'commercial' };
  const path = preview ? '/learner/feedback?learnerId=15&kind=commercial' : '/learner/feedback';
  let finish!: (result: { forms: LearnerFeedbackListItem[] }) => void;
  vi.mocked(feedbackApi.peekMyForms).mockReturnValue([request(1, '2026-11-01')]);
  vi.mocked(feedbackApi.myForms).mockReturnValue(new Promise(resolve => { finish = resolve; }));
  render(<MemoryRouter initialEntries={[path]}><LearnerFeedbackPage /></MemoryRouter>);
  expect(feedbackApi.peekMyForms).toHaveBeenCalledWith(preview ? '15' : undefined);
  expect(feedbackApi.myForms).toHaveBeenCalledTimes(1);
  expect(actions('All feedback requests')).toEqual(['Start Session 1']);
  expect(screen.getByRole('button', { name: /Refreshing/ })).toBeDisabled();
  await act(async () => finish({ forms: [request(2, '2026-12-01')] }));
  expect(actions('All feedback requests')).toEqual(['Start Session 2']);
});

it('keeps both lists visible and makes one request when returning to the tab', async () => {
  vi.stubGlobal('AppIcon', () => null);
  auth.account = { role: 'learner', subjectType: 'learner', subjectId: 15, learnerType: 'commercial' };
  let finish!: (result: { forms: LearnerFeedbackListItem[] }) => void;
  vi.mocked(feedbackApi.myForms)
    .mockResolvedValueOnce({ forms: [request(1, '2026-11-01')] })
    .mockReturnValue(new Promise(resolve => { finish = resolve; }));
  render(<MemoryRouter><LearnerFeedbackPage /></MemoryRouter>);
  await screen.findByRole('button', { name: 'Start Session 1' });
  fireEvent(document, new Event('visibilitychange'));
  fireEvent(window, new Event('focus'));
  expect(feedbackApi.myForms).toHaveBeenCalledTimes(2);
  expect(actions('Action needed')).toEqual(['Start Session 1 from action needed']);
  expect(actions('All feedback requests')).toEqual(['Start Session 1']);
  expect(screen.getByRole('button', { name: /Refresh/ })).toBeDisabled();
  await act(async () => finish({ forms: [request(2, '2026-12-01')] }));
  expect(actions('All feedback requests')).toEqual(['Start Session 2']);
  expect(screen.getByRole('button', { name: 'Refresh' })).toBeEnabled();
});

it('discards a pending refresh and hides the previous list when switching learner previews', async () => {
  vi.stubGlobal('AppIcon', () => null);
  auth.account = { role: 'admin', subjectType: 'staff', subjectId: 22, learnerType: '' };
  let finish!: (result: { forms: LearnerFeedbackListItem[] }) => void;
  vi.mocked(feedbackApi.myForms)
    .mockResolvedValueOnce({ forms: [request(1, '2026-11-01')] })
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
    .mockResolvedValueOnce({ forms: [request(2, '2026-12-01')] });
  render(<MemoryRouter initialEntries={['/learner/feedback?learnerId=15&kind=commercial']}>
    <Link to="?learnerId=16&kind=commercial">Next learner</Link>
    <LearnerFeedbackPage />
  </MemoryRouter>);
  await screen.findByRole('button', { name: 'Start Session 1' });
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  expect(actions('All feedback requests')).toEqual(['Start Session 1']);
  fireEvent.click(screen.getByText('Next learner'));
  expect(screen.queryByText('Session 1')).not.toBeInTheDocument();
  await screen.findByRole('button', { name: 'Start Session 2' });
  await act(async () => finish({ forms: [request(3, '2026-12-10')] }));
  expect(actions('All feedback requests')).toEqual(['Start Session 2']);
});
