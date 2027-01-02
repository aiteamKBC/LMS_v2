import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { readLearnerJson } from '@/api/learnerRead';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { StudioEligibilityGate } from './StudioEligibilityGate';
import { useStudioModuleId } from './StudioEligibilityContext';
import { rememberLearningViewSelection } from './session';
import LearningViewPage from './LearningViewPage';

const state = vi.hoisted(() => ({ account: { id: 1, role: 'learner', subjectId: 7, learnerType: 'commercial' } }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: state.account } }) }));
vi.mock('@/api/learnerRead', async original => ({ ...await original<typeof import('@/api/learnerRead')>(), readLearnerJson: vi.fn() }));

function Content() { return <h1>Authorized module {useStudioModuleId()}</h1>; }
function View({ path = '/studio' }: { path?: string }) {
  return <MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/studio" element={<StudioEligibilityGate><Content /></StudioEligibilityGate>} />
    <Route path="/studio/week/:moduleId/:weekId" element={<StudioEligibilityGate><Content /></StudioEligibilityGate>} />
    <Route path="/studio/:kind/:learnerId" element={<StudioEligibilityGate><Content /></StudioEligibilityGate>} />
    <Route path="/learning-view" element={<LearningViewPage />} />
    <Route path="/learner/home" element={<h1>Tab View</h1>} />
    <Route path="/workspace/learner/:kind/:learnerId" element={<h1>Staff Tab View</h1>} />
  </Routes></MemoryRouter>;
}
beforeEach(() => {
  state.account = { id: 1, role: 'learner', subjectId: 7, learnerType: 'commercial' };
  vi.mocked(readLearnerJson).mockReset().mockResolvedValue({ eligible: true, moduleId: 'M1' });
});
afterEach(() => { cleanup(); clearAllCachedResources(); sessionStorage.clear(); });

it.each(['commercial', 'apprenticeship'])('preserves the dev chooser without a current-module gate (%s)', async kind => {
  state.account.learnerType = kind;
  vi.mocked(readLearnerJson).mockResolvedValue({ eligible: false, moduleId: null });
  render(<View path="/learning-view" />);
  expect(await screen.findByRole('button', { name: 'Continue to Studio View' })).toBeVisible();
  expect(readLearnerJson).not.toHaveBeenCalled();
});

it('keeps both choices available for a saved Studio selection', async () => {
  rememberLearningViewSelection(1, 'studio');
  render(<View path="/learning-view" />);
  expect(await screen.findByRole('button', { name: 'Continue to Studio View' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Continue to Tab View' })).toBeVisible();
  expect(readLearnerJson).not.toHaveBeenCalled();
});

it.each(['/studio', '/studio/week/OTHER/W1'])('sends ineligible learners to Tab without rendering Studio at %s', async path => {
  rememberLearningViewSelection(1, 'studio');
  vi.mocked(readLearnerJson).mockResolvedValue({ eligible: false, moduleId: null });
  render(<View path={path} />);
  expect(await screen.findByRole('heading', { name: 'Tab View' })).toBeVisible();
  expect(screen.queryByText(/Authorized module/)).toBeNull();
  expect(screen.queryByRole('button', { name: /Continue to Studio/ })).toBeNull();
});

it('replaces a direct foreign-module URL with the current Studio home', async () => {
  render(<View path="/studio/week/OTHER/W1" />);
  expect(await screen.findByRole('heading', { name: 'Authorized module M1' })).toBeVisible();
  expect(readLearnerJson).toHaveBeenCalledWith('/learner_api/studio/commercial/7/eligibility/', expect.anything());
});

it.each(['staff', 'admin'])('uses the exact preview learner and preserves the staff Tab destination (%s)', async role => {
  state.account.role = role;
  vi.mocked(readLearnerJson).mockResolvedValue({ eligible: false, moduleId: null });
  render(<View path="/studio/apprenticeship/99" />);
  expect(await screen.findByRole('heading', { name: 'Staff Tab View' })).toBeVisible();
  expect(readLearnerJson).toHaveBeenCalledWith('/learner_api/studio/apprenticeship/99/eligibility/', expect.anything());
});

it('keeps lookup errors visible and supports retry without exposing protected content', async () => {
  vi.mocked(readLearnerJson).mockRejectedValueOnce(new Error('Could not verify module'));
  render(<View />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not verify module');
  expect(screen.queryByText(/Authorized module/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('heading', { name: 'Authorized module M1' })).toBeVisible();
});

it('rechecks eligibility on focus and removes revoked Studio access', async () => {
  render(<View />);
  await screen.findByRole('heading', { name: 'Authorized module M1' });
  vi.mocked(readLearnerJson).mockResolvedValue({ eligible: false, moduleId: null });
  fireEvent.focus(window);
  expect(await screen.findByRole('heading', { name: 'Tab View' })).toBeVisible();
});
it('updates the provided module when the current assignment changes', async () => {
  render(<View />);
  await screen.findByRole('heading', { name: 'Authorized module M1' });
  vi.mocked(readLearnerJson).mockResolvedValue({ eligible: true, moduleId: 'M2' });
  fireEvent.focus(window);
  expect(await screen.findByRole('heading', { name: 'Authorized module M2' })).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'Authorized module M1' })).toBeNull();
});

it('does not reuse the previous account decision or accept an old in-flight reply', async () => {
  let finish!: (data: unknown) => void;
  vi.mocked(readLearnerJson).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const view = render(<View />);
  await waitFor(() => expect(readLearnerJson).toHaveBeenCalledTimes(1));
  state.account = { ...state.account, id: 2, subjectId: 8 };
  vi.mocked(readLearnerJson).mockResolvedValue({ eligible: false, moduleId: null });
  view.rerender(<View />);
  expect(await screen.findByRole('heading', { name: 'Tab View' })).toBeVisible();
  await act(async () => finish({ eligible: true, moduleId: 'M1' }));
  expect(screen.queryByText(/Authorized module/)).toBeNull();
});

it.each([{ eligible: true, moduleId: null }, { eligible: 'yes', moduleId: 'M1' }])('fails closed on an invalid response', async response => {
  vi.mocked(readLearnerJson).mockResolvedValue(response);
  render(<View />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not verify');
  expect(screen.queryByText(/Authorized module/)).toBeNull();
});
