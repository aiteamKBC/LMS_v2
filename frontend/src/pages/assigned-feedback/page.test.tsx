import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { PropsWithChildren } from 'react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { AuthUser } from '@/api/auth';
import { feedbackApi, type LearnerFeedbackListItem } from '@/api/feedback';
import { qrFeedbackApi } from '@/api/qrFeedback';
import { RequireAuth } from '@/components/feature/RequireAuth';
import { feedbackSignInQuery } from '@/lib/feedbackSignIn';
import AssignedFeedbackEntryPage from './entry';
import AssignedFeedbackPage from './page';

const { auth, logoutForFeedback } = vi.hoisted(() => ({ auth: { account: null as AuthUser | null }, logoutForFeedback: vi.fn() }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth, logoutForFeedback, isInitialized: true }) }));
vi.mock('@/features/old-otjh/hooks', () => ({ OldOtjhGate: ({ children }: PropsWithChildren) => children }));
vi.mock('@/components/feature/FirstSessionGate', () => ({ FirstSessionGate: ({ children }: PropsWithChildren) => children }));
vi.mock('@/api/feedback', () => ({ feedbackApi: { myForms: vi.fn(), employerForms: vi.fn(), latestAssignedRsvp: vi.fn() } }));
vi.mock('@/api/qrFeedback', () => ({ qrFeedbackApi: { open: vi.fn(), submit: vi.fn() } }));

const learner: AuthUser = { id: 2, email: 'learner@example.test', displayName: 'Example learner', role: 'learner',
  subjectType: 'learner', subjectId: 15, permissions: [], hasPassword: true, lastLoginAt: null };
const employer: AuthUser = { ...learner, role: 'employer', subjectType: 'employer', subjectId: 29 };

function item(fields: Partial<LearnerFeedbackListItem> = {}): LearnerFeedbackListItem {
  return { id: 11, title: 'Example feedback', description: '', formType: 'general', assignedAt: '2026-12-01T11:00:00Z',
    dueDate: null, status: 'not_started', responseId: null, deliveryId: null, sessionTitle: '', sessionStartsAt: null,
    moduleName: '', ...fields };
}

function Destination() {
  const location = useLocation();
  return <output data-testid="destination">{location.pathname}{location.search}{location.hash}</output>;
}

function open(type: string, entry = false) {
  render(<MemoryRouter initialEntries={[`/feedback/assigned/${type}${entry ? '' : '/open'}`]}><Routes>
    <Route path="/feedback/assigned/:formType" element={<AssignedFeedbackEntryPage />} />
    <Route element={<RequireAuth />}>
      <Route path="/feedback/assigned/:formType/open" element={<AssignedFeedbackPage />} />
    </Route>
    <Route path="*" element={<Destination />} />
  </Routes></MemoryRouter>);
}

beforeEach(() => { vi.resetAllMocks(); sessionStorage.clear(); auth.account = learner; });
afterEach(cleanup);

it.each([
  ['general', {}, '/learner/feedback/12'],
  ['post_lecture', { deliveryId: 19 }, '/learner/feedback/delivery/19'],
  ['mid_module', { deliveryId: 19 }, '/learner/feedback/delivery/19'],
  ['end_module', { deliveryId: 19 }, '/learner/feedback/delivery/19'],
  ['post_mcm_review', { reviewDeliveryId: 25 }, '/learner/feedback/review/25'],
  ['post_progress_review', { reviewDeliveryId: 25 }, '/learner/feedback/review/25'],
  ['post_epa_review', { reviewDeliveryId: 25 }, '/learner/feedback/review/25'],
  ['attendee_feedback', { eventRecipientId: 33 }, '/learner/feedback/12?eventRecipientId=33'],
] as const)('opens the newest %s assignment, including completed feedback', async (formType, context, path) => {
  const otherType = formType === 'general' ? 'post_mcm_review' : 'general';
  vi.mocked(feedbackApi.myForms).mockResolvedValue({ forms: [
    item({ formType }),
    item({ id: 13, formType: otherType, assignedAt: '2026-12-08T11:00:00Z' }),
    item({ ...context, id: 12, formType, assignedAt: '2026-12-04T11:00:00Z', status: 'completed' }),
  ] });
  open(formType);
  expect(await screen.findByTestId('destination')).toHaveTextContent(path);
  expect(feedbackApi.myForms).toHaveBeenCalledWith();
});

it('opens the latest confirmed post-event assignment rather than a newly imported roster', async () => {
  vi.mocked(feedbackApi.myForms).mockResolvedValue({ forms: [
    item({ id: 10, formType: 'post_event', eventRecipientId: 21, assignedAt: '2026-12-10T11:00:00Z',
      eventAssignment: { confirmed: true, assignedAt: '2026-12-02T11:00:00Z' } }),
    item({ id: 11, formType: 'post_event', eventRecipientId: 22,
      eventAssignment: { confirmed: true, assignedAt: '2026-12-04T11:00:00Z' } }),
    item({ id: 12, formType: 'post_event', eventRecipientId: 23,
      eventAssignment: { confirmed: false, assignedAt: '2026-12-10T11:00:00Z' } }),
  ] });
  open('post_event');
  expect(await screen.findByTestId('destination')).toHaveTextContent('/learner/feedback/11?eventRecipientId=22');
});

it('uses the signed-in employer account for latest employer feedback', async () => {
  auth.account = employer;
  vi.mocked(feedbackApi.employerForms).mockResolvedValue({ forms: [{ id: 81, title: 'Example review', learnerName: 'Example learner',
    reviewName: 'Review', completedAt: '', assignedAt: '', status: 'not_started' }] });
  open('post_progress_review_employer');
  expect(await screen.findByTestId('destination')).toHaveTextContent('/employers/29/feedback/81');
  expect(feedbackApi.employerForms).toHaveBeenCalledWith('29');
});

it.each(['admin', 'learner', null] as const)('opens a blank public form and saves a new response with session %s', async role => {
  auth.account = role === 'admin' ? { ...learner, role, subjectType: 'staff', access: 'super-admin' } : role === 'learner' ? learner : null;
  vi.mocked(qrFeedbackApi.open).mockResolvedValue({
    token: 'sample-token', form: { title: 'Public module survey', description: '', instructions: '', sections: [
      { title: 'Module', description: '', questions: [{ id: 17, type: 'long_text', text: 'How was the module?', helpText: '', required: true, config: {} }] },
    ] },
  });
  vi.mocked(qrFeedbackApi.submit).mockResolvedValue({ submitted: true });
  open('end_module', true);
  expect(screen.getByLabelText('Email address')).toBeRequired();
  enterEmail(learner.email);
  const answer = await screen.findByRole('textbox', { name: /How was the module/ });
  expect(answer).toHaveValue('');
  expect(screen.getByText(learner.email, { exact: true })).toBeInTheDocument();
  if (role === 'learner') expect(screen.getByText(`Welcome, ${learner.displayName}.`)).toBeInTheDocument();
  else expect(screen.queryByText(/Welcome,/)).not.toBeInTheDocument();
  fireEvent.change(answer, { target: { value: 'The exercises helped.' } });
  fireEvent.click(screen.getByRole('button', { name: /^Submit$/ }));
  expect(await screen.findByText('Thank you. Your feedback has been submitted.')).toBeInTheDocument();
  expect(qrFeedbackApi.open).toHaveBeenCalledWith('end_module', learner.email);
  expect(qrFeedbackApi.submit).toHaveBeenCalledWith('end_module', learner.email, 'sample-token', { 17: 'The exercises helped.' });
  expect(feedbackApi.myForms).not.toHaveBeenCalled();
  expect(feedbackApi.employerForms).not.toHaveBeenCalled();
  expect(logoutForFeedback).not.toHaveBeenCalled();
});

it('explains when no public QR form has been selected', async () => {
  vi.mocked(qrFeedbackApi.open).mockRejectedValue(new Error('No feedback form is available for this type right now.'));
  open('end_module', true);
  enterEmail(learner.email);
  expect(await screen.findByRole('alert')).toHaveTextContent('No feedback form is available for this type right now.');
  expect(feedbackApi.myForms).not.toHaveBeenCalled();
});

it('requires a session on the form-opening route even if it is opened directly', async () => {
  auth.account = null;
  open('end_module');
  expect(await screen.findByTestId('destination')).toHaveTextContent(`/login${feedbackSignInQuery('/feedback/assigned/end_module/open')}`);
  expect(feedbackApi.myForms).not.toHaveBeenCalled();
});

it('opens the active RSVP invitation without sending it', async () => {
  vi.mocked(feedbackApi.latestAssignedRsvp).mockResolvedValue({ token: 'session-rsvp.example' });
  open('event_rsvp');
  expect(await screen.findByTestId('destination')).toHaveTextContent('/event-rsvp#token=session-rsvp.example');
});

it('shows no available assignment and never looks up a different account type', async () => {
  vi.mocked(feedbackApi.myForms).mockResolvedValue({ forms: [] });
  open('mid_module');
  expect(await screen.findByText('You have no available feedback of this type.')).toBeInTheDocument();
  cleanup();
  open('post_progress_review_employer');
  expect(screen.getByText('Sign in with your employer account to open this feedback.')).toBeInTheDocument();
  expect(feedbackApi.employerForms).not.toHaveBeenCalled();
});

function enterEmail(email: string) {
  fireEvent.change(screen.getByLabelText('Email address'), { target: { value: email } });
  fireEvent.click(screen.getByRole('button', { name: 'Open feedback' }));
}
