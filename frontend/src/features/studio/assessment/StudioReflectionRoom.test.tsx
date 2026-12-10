import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { StudioReflectionRoom } from './StudioReflectionRoom';

const mocks = vi.hoisted(() => ({ account: { id: 7, role: 'learner', subjectType: 'learner', subjectId: 42 }, assigned: true, open: true, submit: vi.fn(), start: vi.fn() }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: mocks.account }, isInitialized: true }) }));
vi.mock('@/hooks/useLearnerWorkspaceAccess', () => ({ useLearnerWorkspaceAccess: () => ({ canProgress: true }) }));
vi.mock('@/hooks/useComponentAccessWindow', () => ({ useComponentAccessWindow: () => ({ open: mocks.open }) }));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: vi.fn(async () => ({ name: 'Synthetic learner', ksbs: [], componentProgress: [], videoProgress: [] })) }));
vi.mock('@/api/evidence', () => ({ fetchEvidence: vi.fn(async () => []) }));
vi.mock('@/api/reflectionSubmission', () => ({ loadLearningReflectionSubmission: vi.fn(async () => null) }));
vi.mock('@/api/components', () => ({ submitComponentProgress: mocks.submit }));
vi.mock('@/api/timeTracking', () => ({ startTimeTracking: mocks.start, checkpointTimeTracking: vi.fn() }));
vi.mock('@/pages/learner/video-watch/weekPreview', async original => ({
  ...await original<typeof import('@/pages/learner/video-watch/weekPreview')>(),
  placeActivity: () => ({ weekComponents: mocks.assigned ? [{ componentId: 'REFLECT', type: 'reflection', title: 'Weekly reflection', reflectionPrompt: 'Describe your learning', reflectionQuestion: 'How will you apply it?', reflectionRequired: true }] : [] }),
}));
// The real form's validation/save contract is covered by its unchanged suite and
// the network-isolated browser flow. Here verify the lifecycle callback boundary.
vi.mock('@/components/feature/ReflectionWindow', () => ({ ReflectionWindow: ({ onSubmit, reflectionQuestion }: { onSubmit: (value: { ksbs: string[]; feedback: string; reportedTime: string; timeTakenSeconds: number; timeEntrySource: 'timer' }) => void; reflectionQuestion: string }) => <div>{reflectionQuestion}<button onClick={() => onSubmit({ ksbs: ['K1'], feedback: 'Canonical reflection', reportedTime: '5 minutes', timeTakenSeconds: 300, timeEntrySource: 'timer' })}>Submit reflection</button></div> }));
const navigation = { weekHref: '/week', pointHref: '/point', pointLabel: 'Channel choices', eyebrow: 'Reflection', completionHref: '/learner/component/commercial/42/REFLECT' };
function view() { return render(<MemoryRouter><StudioReflectionRoom kind="commercial" learnerId="42" componentId="REFLECT" title="Weekly reflection" navigation={navigation} /></MemoryRouter>); }
beforeEach(() => {
  vi.clearAllMocks(); mocks.account = { id: 7, role: 'learner', subjectType: 'learner', subjectId: 42 }; mocks.assigned = true; mocks.open = true;
  mocks.start.mockResolvedValue({ trackingToken: 'same-token', sessionId: 'same-session', startedAt: new Date().toISOString() });
  mocks.submit.mockResolvedValue({ record: { timeTaken: '05:00', countedSeconds: 300 } });
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Unapproved network request'))));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('uses the existing prompt, choice, reflection callback and canonical progress once', async () => {
  view(); fireEvent.click(await screen.findByRole('button', { name: 'Continue to reflection' }));
  expect(screen.getByText('Describe your learning')).toBeVisible();
  fireEvent.click(await screen.findByRole('button', { name: /Add reflection/i }));
  expect(screen.getByText('How will you apply it?')).toBeVisible();
  const submit = screen.getByRole('button', { name: 'Submit reflection' }); fireEvent.click(submit); fireEvent.click(submit);
  await screen.findByText('Reflection recorded');
  expect(mocks.submit).toHaveBeenCalledTimes(1);
  expect(mocks.submit).toHaveBeenCalledWith('REFLECT', 'commercial', '42', expect.objectContaining({ ksbs: ['K1'], feedback: 'Canonical reflection', timeTakenSeconds: 300, timeEntrySource: 'timer', skipReflection: false }));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:05:00');
});

it.each(['staff', 'admin'])('makes %s preview read-only without starting the reflection editor or session', async role => {
  mocks.account = { id: 9, role, subjectType: 'staff', subjectId: 9 }; view();
  await screen.findByText(/Preview only/);
  expect(screen.queryByRole('button', { name: 'Continue to reflection' })).toBeNull();
  expect(mocks.start).not.toHaveBeenCalled(); expect(mocks.submit).not.toHaveBeenCalled();
});

it.each(['unassigned', 'closed', 'other-learner'])('does not expose the reflection prompt for %s access', async refusal => {
  if (refusal === 'unassigned') mocks.assigned = false;
  if (refusal === 'closed') mocks.open = false;
  if (refusal === 'other-learner') mocks.account.subjectId = 99;
  view(); await waitFor(() => expect(screen.queryByText('Loading your reflection…')).toBeNull());
  expect(screen.queryByText('Describe your learning')).toBeNull(); expect(mocks.start).not.toHaveBeenCalled();
});
