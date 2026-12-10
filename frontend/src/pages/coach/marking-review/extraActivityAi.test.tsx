import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import CoachMarkingReviewPage from './page';

const mocks = vi.hoisted(() => ({ fetch: vi.fn(), document: vi.fn(), evidence: vi.fn() }));
vi.mock('@/lib/coachFetch', () => ({ coachFetch: mocks.fetch }));
vi.mock('@/api/reflectionSubmission', () => ({ loadLearningReflectionSubmission: mocks.document }));
vi.mock('@/api/evidence', () => ({ fetchEvidence: mocks.evidence, getEvidenceDownloadUrl: vi.fn() }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({ isInitialized: true, email: 'coach@example.invalid', name: 'Example Coach' }) }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: React.ReactNode }) => <>{children}</> }));

const item = { id: 'activity-1', activityId: 'extra:activity-1', activityType: 'extra_activity',
  learnerId: '7', learnerKind: 'apprenticeship', learner: 'Example Learner', programme: 'Example Programme',
  activityTitle: 'External learning', status: 'pending', ksbCodes: [], ksbExplanations: {}, selectedBenefits: [],
  coachFeedback: 'Existing saved feedback', actualTimeHours: '2', submittedAt: '2026-12-01' };
const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
let draft: () => Promise<Response>;

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected network access'); }));
  mocks.document.mockReset().mockResolvedValue({ assignmentAnswer: 'Completed a project', whatYouLearned: 'Measured outcomes' });
  mocks.evidence.mockReset().mockResolvedValue([]);
  draft = async () => response({ feedback: 'Suggested feedback', meta: { ksbCount: 0, evidenceFiles: [] } });
  mocks.fetch.mockReset().mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/ai-prompt')) return response({ prompt: 'Original criteria', kind: 'assignment', available: true });
    if (url.endsWith('/ai-feedback')) return draft();
    if (init?.method === 'PATCH') return response({ id: item.id, status: 'accepted' });
    if (url.includes('/extra-activities?')) return response({ items: [{ ...item, title: item.activityTitle, hours: '2' }], total: 1 });
    return response({ item });
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function review() {
  return render(<MemoryRouter initialEntries={['/coach/extra-activities/activity-1']}><Routes>
    <Route path="/coach/extra-activities/:submissionId" element={<CoachMarkingReviewPage />} />
    <Route path="/coach/extra-activities" element={<p>Activity queue</p>} />
  </Routes></MemoryRouter>);
}

async function generateButton() {
  const button = await screen.findByRole('button', { name: 'Generate AI draft' });
  await waitFor(() => expect(button).toBeEnabled());
  return button;
}

it('loads native instructions and generates a draft without making a decision', async () => {
  review();
  fireEvent.click(await generateButton());
  await screen.findByText(/AI-assisted draft generated/);
  expect(screen.getByRole('textbox', { name: 'Review feedback editor' })).toHaveTextContent('Suggested feedback');
  expect(mocks.fetch).toHaveBeenCalledWith('/coach_api/coach/extra-activities/activity-1/ai-prompt');
  expect(mocks.fetch).toHaveBeenCalledWith('/coach_api/coach/extra-activities/activity-1/ai-feedback', { method: 'POST' });
  expect(mocks.fetch.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false);
  expect(mocks.fetch.mock.calls.some(([url]) => url.includes('/marking-queue'))).toBe(false);
});

it('sends edited instructions and a guide through the native AI route', async () => {
  review();
  await generateButton();
  fireEvent.click(screen.getByRole('button', { name: 'AI marking instructions' }));
  const prompt = await screen.findByDisplayValue('Original criteria');
  fireEvent.change(prompt, { target: { value: 'Check the stated outcomes.' } });
  const file = new File(['Use these criteria.'], 'guide.txt', { type: 'text/plain' });
  fireEvent.change(screen.getByLabelText('Upload marking guidance'), { target: { files: [file] } });
  fireEvent.click(await generateButton());
  await screen.findByText(/AI-assisted draft generated/);
  const call = mocks.fetch.mock.calls.find(([url]) => url.endsWith('/ai-feedback'));
  expect((call?.[1]?.body as FormData).get('prompt')).toBe('Check the stated outcomes.');
  expect(((call?.[1]?.body as FormData).get('promptFile') as File).name).toBe('guide.txt');
});

it('retains existing feedback when generation fails and allows a retry', async () => {
  draft = async () => response({ detail: 'The AI service is unavailable.' }, 502);
  review();
  fireEvent.click(await generateButton());
  await screen.findByText('The AI service is unavailable.');
  expect(screen.getByRole('textbox', { name: 'Review feedback editor' })).toHaveTextContent('Existing saved feedback');
  expect(await generateButton()).toBeEnabled();
});

it('blocks generation until the full extra activity has loaded', async () => {
  mocks.document.mockRejectedValue(new Error('Unavailable'));
  review();
  await screen.findByRole('alert');
  expect(screen.getByRole('button', { name: 'Generate AI draft' })).toBeDisabled();
  expect(mocks.fetch.mock.calls.some(([url]) => url.endsWith('/ai-feedback'))).toBe(false);
});

it('keeps edits made while a draft is generating', async () => {
  let finish!: (value: Response) => void;
  draft = () => new Promise(resolve => { finish = resolve; });
  review();
  fireEvent.click(await generateButton());
  await waitFor(() => expect(finish).toBeTypeOf('function'));
  const editor = screen.getByRole('textbox', { name: 'Review feedback editor' });
  editor.innerHTML = '<p>My own feedback during generation.</p>';
  fireEvent.input(editor);
  await act(async () => { finish(response({ feedback: 'Late AI draft' })); });
  await screen.findByText(/Your edits have been kept/);
  expect(editor).toHaveTextContent('My own feedback during generation.');
  expect(editor).not.toHaveTextContent('Late AI draft');
});

it('discards a draft response when another activity is opened', async () => {
  const other = { ...item, id: 'activity-2', activityId: 'extra:activity-2', activityTitle: 'Second activity', coachFeedback: 'Second saved feedback' };
  const original = mocks.fetch.getMockImplementation()!;
  mocks.fetch.mockImplementation((url: string, init?: RequestInit) => {
    if (url.includes('/extra-activities?')) return Promise.resolve(response({ items: [item, other].map(row => ({ ...row, title: row.activityTitle })) }));
    if (url.endsWith('/activity-2')) return Promise.resolve(response({ item: other }));
    return original(url, init);
  });
  let finish!: (value: Response) => void;
  draft = () => new Promise(resolve => { finish = resolve; });
  review();
  fireEvent.click(await generateButton());
  await waitFor(() => expect(finish).toBeTypeOf('function'));
  fireEvent.click(screen.getByRole('button', { name: /Second activity/ }));
  await screen.findByRole('heading', { name: 'Second activity' });
  await act(async () => { finish(response({ feedback: 'Draft for the first activity' })); });
  expect(screen.getByRole('textbox', { name: 'Review feedback editor' })).toHaveTextContent('Second saved feedback');
  expect(screen.queryByText(/AI-assisted draft generated/)).not.toBeInTheDocument();
});

it('saves the coach-edited draft only after an explicit decision', async () => {
  review();
  fireEvent.click(await generateButton());
  await screen.findByText(/AI-assisted draft generated/);
  const editor = screen.getByRole('textbox', { name: 'Review feedback editor' });
  editor.innerHTML = '<p>Coach-checked final feedback.</p>';
  fireEvent.input(editor);
  fireEvent.click(screen.getByRole('button', { name: 'Accept extra activity and send feedback' }));
  await screen.findByText('Activity queue');
  const saved = mocks.fetch.mock.calls.find(([, init]) => init?.method === 'PATCH');
  expect(saved?.[0]).toBe('/coach_api/coach/extra-activities/activity-1');
  expect(JSON.parse(saved?.[1]?.body as string)).toMatchObject({ decision: 'accepted', feedback: '<p>Coach-checked final feedback.</p>' });
});
