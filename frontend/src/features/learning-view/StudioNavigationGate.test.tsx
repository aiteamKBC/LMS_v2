import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { readLearnerJson } from '@/api/learnerRead';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { Sidebar } from '@/components/feature/Sidebar';
import { StudentHomeHeader } from '@/pages/learner/home/StudentHomeHeader';
import { rememberLearningViewSelection } from './session';

const state = vi.hoisted(() => ({
  account: { id: 1, role: 'learner', subjectId: 7, learnerType: 'commercial' },
  logout: vi.fn(), closeMobile: vi.fn(),
}));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({
  auth: { account: state.account }, canSeeNavItem: () => true, logout: state.logout,
}) }));
vi.mock('@/api/learnerRead', async original => ({
  ...await original<typeof import('@/api/learnerRead')>(), readLearnerJson: vi.fn(),
}));

function View({ mobileOpen = false }: { mobileOpen?: boolean }) {
  return <MemoryRouter initialEntries={['/studio/apprenticeship/999']}>
    <StudentHomeHeader name="Synthetic learner" homeHref="/learner/home" identity="commercial:7"
      events={[]} loading={false} error={false} onRetry={() => {}} />
    <Sidebar role="learner" roleLabel="Learner" navItems={[]} mobileOpen={mobileOpen} onCloseMobile={state.closeMobile} />
  </MemoryRouter>;
}
function openAccountMenu() {
  fireEvent.click(screen.getByRole('button', { name: 'Synthetic learner, account menu' }));
}
function switchLinks() { return screen.queryAllByText('Switch learning view'); }
async function settleReads() { await act(async () => {}); }

beforeEach(() => {
  state.account = { id: 1, role: 'learner', subjectId: 7, learnerType: 'commercial' };
  state.logout.mockReset(); state.closeMobile.mockReset();
  vi.mocked(readLearnerJson).mockReset().mockResolvedValue({ eligible: true, moduleId: 'CURRENT' });
});
afterEach(() => { cleanup(); clearAllCachedResources(); sessionStorage.clear(); localStorage.clear(); });

it.each(['commercial', 'apprenticeship'])('shows account and both sidebar links only after current eligibility (%s)', async kind => {
  state.account.learnerType = kind;
  const pending: Array<(value: unknown) => void> = [];
  vi.mocked(readLearnerJson).mockImplementation(() => new Promise(resolve => pending.push(resolve)));
  render(<View />); openAccountMenu();
  expect(switchLinks()).toHaveLength(0);
  await act(async () => pending.forEach(resolve => resolve({ eligible: true, moduleId: 'CURRENT' })));
  expect(switchLinks()).toHaveLength(3);
  expect(screen.getByRole('menuitem', { name: 'Switch learning view' })).toHaveAttribute('href', '/learning-view');
  expect(readLearnerJson).toHaveBeenCalledWith(`/learner_api/studio/${kind}/7/eligibility/`,
    expect.objectContaining({ force: true, ttlMs: 0 }));
  expect(vi.mocked(readLearnerJson).mock.calls.every(([url]) => url.includes(`/${kind}/7/`))).toBe(true);
});

it('hides every entry when the server denies the current module despite a saved Studio choice', async () => {
  rememberLearningViewSelection(1, 'studio');
  vi.mocked(readLearnerJson).mockResolvedValue({ eligible: false, moduleId: null });
  render(<View />); openAccountMenu(); await settleReads();
  expect(switchLinks()).toHaveLength(0);
  expect(screen.getByRole('menuitem', { name: 'My Profile' })).toBeVisible();
  fireEvent.keyDown(screen.getByRole('menuitem', { name: 'My Profile' }), { key: 'ArrowDown' });
  expect(screen.getByRole('menuitem', { name: 'Settings' })).toHaveFocus();
  fireEvent.keyDown(screen.getByRole('menuitem', { name: 'Settings' }), { key: 'ArrowDown' });
  expect(screen.getByRole('menuitem', { name: 'Sign out' })).toHaveFocus();
  fireEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }));
  expect(state.logout).toHaveBeenCalledOnce();
});

it.each(['error', 'malformed'])('keeps links hidden when eligibility is %s', async outcome => {
  if (outcome === 'error') vi.mocked(readLearnerJson).mockRejectedValue(new Error('Unavailable'));
  else vi.mocked(readLearnerJson).mockResolvedValue({ eligible: true, moduleId: null });
  render(<View />); openAccountMenu(); await settleReads();
  expect(switchLinks()).toHaveLength(0);
});

it('hides links during revalidation and after current eligibility is revoked', async () => {
  render(<View />); openAccountMenu();
  await waitFor(() => expect(switchLinks()).toHaveLength(3));
  const pending: Array<(value: unknown) => void> = [];
  vi.mocked(readLearnerJson).mockImplementation(() => new Promise(resolve => pending.push(resolve)));
  fireEvent.focus(window);
  expect(switchLinks()).toHaveLength(0);
  await act(async () => pending.forEach(resolve => resolve({ eligible: false, moduleId: null })));
  expect(switchLinks()).toHaveLength(0);
});

it('discards eligibility from the previous account and its late responses', async () => {
  const pending: Array<(value: unknown) => void> = [];
  vi.mocked(readLearnerJson).mockImplementation(() => new Promise(resolve => pending.push(resolve)));
  const view = render(<View />); openAccountMenu();
  state.account = { ...state.account, id: 2, subjectId: 8 };
  vi.mocked(readLearnerJson).mockResolvedValue({ eligible: false, moduleId: null });
  view.rerender(<View />); await settleReads();
  await act(async () => pending.forEach(resolve => resolve({ eligible: true, moduleId: 'OLD' })));
  expect(switchLinks()).toHaveLength(0);
  expect(readLearnerJson).toHaveBeenCalledWith('/learner_api/studio/commercial/8/eligibility/', expect.anything());
});

it('does not retain a successful decision when the signed-in account changes', async () => {
  const view = render(<View />); openAccountMenu();
  await waitFor(() => expect(switchLinks()).toHaveLength(3));
  state.account = { ...state.account, id: 2 };
  vi.mocked(readLearnerJson).mockImplementation(() => new Promise(() => {}));
  view.rerender(<View />);
  expect(switchLinks()).toHaveLength(0);
});

it('hides a previously eligible decision if revalidation fails, and recovers on focus', async () => {
  render(<View />); openAccountMenu();
  await waitFor(() => expect(switchLinks()).toHaveLength(3));
  vi.mocked(readLearnerJson).mockRejectedValue(new Error('Unavailable'));
  fireEvent.focus(window); await settleReads();
  expect(switchLinks()).toHaveLength(0);
  vi.mocked(readLearnerJson).mockResolvedValue({ eligible: true, moduleId: 'CURRENT' });
  fireEvent.focus(window);
  await waitFor(() => expect(switchLinks()).toHaveLength(3));
});

it.each(['staff', 'admin', 'employer'])('does not use the preview URL to expose learner navigation to %s', async role => {
  state.account.role = role;
  render(<View />); openAccountMenu(); await settleReads();
  expect(switchLinks()).toHaveLength(0);
  expect(readLearnerJson).not.toHaveBeenCalled();
});

it('preserves the mobile close action when an eligible learner switches view', async () => {
  render(<View mobileOpen />);
  await waitFor(() => expect(switchLinks()).toHaveLength(2));
  const mobile = screen.getByRole('button', { name: 'Close navigation' }).parentElement;
  const link = mobile?.querySelector<HTMLAnchorElement>('a[href="/learning-view"]');
  expect(link).toBeTruthy();
  if (!link) throw new Error('Eligible mobile navigation link is missing');
  fireEvent.click(link);
  expect(state.closeMobile).toHaveBeenCalledOnce();
});
