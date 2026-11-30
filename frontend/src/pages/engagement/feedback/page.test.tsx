import type { ReactNode } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { feedbackApi, type FeedbackResponse } from '@/api/feedback';
import { buildFeedbackResponsePdf } from '@/features/feedback/feedbackResponsePdf';
import FeedbackPage from './page';

vi.mock('@/api/feedback', () => ({ feedbackApi: {
  listForms: vi.fn(), responses: vi.fn(), response: vi.fn(), analytics: vi.fn(),
} }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock('@/hooks/useOperatorIdentity', () => ({ useOperatorIdentity: () => ({ name: 'Synthetic reviewer', role: 'staff' }) }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function response(overrides: Partial<FeedbackResponse> = {}): FeedbackResponse {
  return {
    id: 1, formId: 5, formTitle: 'Workshop feedback', templateKey: 'workshop',
    formType: 'attendee_feedback', learnerId: '', learnerName: 'Example guest', programme: '',
    deliveryId: null, sessionTitle: '', sessionStartsAt: null, tutorName: '',
    status: 'completed', startedAt: '2026-11-30T12:00:00Z', updatedAt: '2026-11-30T12:01:00Z',
    submittedAt: '2026-11-30T12:01:00Z', sections: [], ...overrides,
  };
}

it('labels guest and learner responses separately in the table and response details', async () => {
  const guest = response();
  const learner = response({ id: 2, learnerId: '11', learnerName: 'Example learner' });
  const employer = response({ id: 3, formType: 'post_progress_review_employer', learnerId: '11', learnerName: 'Example employer' });
  vi.mocked(feedbackApi.listForms).mockResolvedValue({ forms: [], summary: { totalForms: 0, publishedForms: 0, draftForms: 0, totalResponses: 3 } });
  vi.mocked(feedbackApi.responses).mockResolvedValue({ responses: [guest, learner, employer] });
  vi.mocked(feedbackApi.analytics).mockResolvedValue({ analytics: {} as never });
  vi.mocked(feedbackApi.response).mockResolvedValue({ response: guest });
  render(<MemoryRouter><FeedbackPage /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: 'Responses' }));
  const table = await screen.findByRole('table', { name: 'Feedback responses' });
  const guestRow = within(table).getByText('Example guest').closest('tr')!;
  expect(within(guestRow).getByText('Guest')).toBeInTheDocument();
  expect(within(guestRow).queryByText('Learner')).not.toBeInTheDocument();
  expect(within(within(table).getByText('Example learner').closest('tr')!).getByText('Learner')).toBeInTheDocument();
  expect(within(within(table).getByText('Example employer').closest('tr')!).getByText('Employer')).toBeInTheDocument();
  fireEvent.click(within(guestRow).getByRole('button', { name: guest.formTitle }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('Guest')).toBeInTheDocument();
  expect(within(dialog).queryByText('Learner')).not.toBeInTheDocument();
});

it.each([
  ['attendee_feedback', '', 'Guest'],
  ['attendee_feedback', '11', 'Learner'],
  ['attendee_feedback', null, 'Attendee'],
  ['post_event', '', 'Guest'],
  ['event_rsvp', '', 'Guest'],
  ['general', null, 'Learner'],
  ['post_progress_review_employer', '11', 'Employer'],
] as const)('uses the same respondent label in the PDF for %s / %s', async (formType, learnerId, label) => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue({ ok: false } as Response);
  const doc = await buildFeedbackResponsePdf(response({ formType, learnerId }));
  const output = doc.output();
  expect(output).toContain(`(${label}) Tj`);
  if (label === 'Guest') expect(output).not.toContain('(Learner) Tj');
});
