import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import type { PropsWithChildren } from 'react';
import type { AuthUser } from '@/api/auth';
import { RequireAuth } from '@/components/feature/RequireAuth';
import LoginPage from './page';
import { pendingUnmatchedReview, rememberUnmatchedReview, unmatchedReviewFor, unmatchedReviewLoginPath } from '@/lib/unmatchedReviewIntent';

const mocks = vi.hoisted(() => ({ account: null as AuthUser | null, login: vi.fn(), initialized: true }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: mocks.account }, isInitialized: mocks.initialized, login: mocks.login }) }));
vi.mock('@/features/old-otjh/hooks', () => ({ OldOtjhGate: ({ children }: PropsWithChildren) => children }));
vi.mock('@/components/feature/LearnerProgrammeGate', () => ({ LearnerProgrammeGate: ({ children }: PropsWithChildren) => children }));
vi.mock('@/components/feature/FirstSessionGate', () => ({ FirstSessionGate: ({ children }: PropsWithChildren) => children }));
vi.mock('./AndroidInstaller', () => ({ default: () => null }));

const coach: AuthUser = { id: 1, email: 'coach@example.test', displayName: 'Test coach', role: 'staff', subjectType: 'staff',
  subjectId: 1, hasPassword: true, lastLoginAt: null, permissions: [], access: 'coach', accesses: ['coach'], accessHome: '/coach/dashboard' };
const target = '/coach/attendance/unmatched?seriesId=S1&sessionNumber=11&moduleId=M1';
function Destination() { const location = useLocation(); return <p data-testid="destination">{location.pathname}{location.search}</p>; }
function App({ entry = target }: { entry?: string }) {
  return <MemoryRouter initialEntries={[entry]}><Routes>
    <Route path="/login" element={<LoginPage />} /><Route path="/" element={<LoginPage />} />
    <Route element={<RequireAuth />}><Route path="/coach/attendance/unmatched" element={<Destination />} /></Route>
    <Route path="*" element={<Destination />} />
  </Routes></MemoryRouter>;
}
beforeEach(() => {
  vi.clearAllMocks(); sessionStorage.clear(); mocks.account = null; mocks.initialized = true;
  mocks.login.mockImplementation(async () => { mocks.account = coach; return coach; });
});
afterEach(cleanup);

describe('Unmatched email sign-in destination', () => {
  it('opens the exact session immediately for a signed-in coach', async () => {
    mocks.account = coach;
    render(<App />);
    expect(await screen.findByTestId('destination')).toHaveTextContent(target);
  });
  it('returns a signed-out coach to the emailed session after password sign-in', async () => {
    render(<App />);
    fireEvent.change(await screen.findByLabelText('Email address'), { target: { value: coach.email } });
    fireEvent.change(screen.getByLabelText('Password', { exact: true }), { target: { value: 'Example-password-for-test' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in to Workspace' }));
    expect(await screen.findByTestId('destination')).toHaveTextContent(target);
    expect(pendingUnmatchedReview()).toBeNull();
  });
  it('resumes the same fixed destination when Microsoft returns to the root page', async () => {
    rememberUnmatchedReview(target);
    mocks.account = coach;
    render(<App entry="/" />);
    expect(await screen.findByTestId('destination')).toHaveTextContent(target);
    expect(pendingUnmatchedReview()).toBeNull();
  });
  it('waits for restored session identity before consuming the Microsoft return', async () => {
    rememberUnmatchedReview(target); mocks.initialized = false;
    const view = render(<App entry="/" />);
    expect(pendingUnmatchedReview()).toBe(target);
    await act(async () => { mocks.account = coach; mocks.initialized = true; view.rerender(<App entry="/" />); });
    expect(await screen.findByTestId('destination')).toHaveTextContent(target);
  });
  it('keeps normal login at the account home', async () => {
    mocks.account = coach;
    render(<App entry="/login?next=https://outside.example.test" />);
    expect(await screen.findByTestId('destination')).toHaveTextContent('/coach/dashboard');
  });
  it('preserves the existing learner lecture-feedback intent', async () => {
    mocks.account = { ...coach, role: 'learner', subjectType: 'learner', access: undefined, accesses: [] };
    render(<App entry="/login?lectureFeedback=1" />);
    expect(await screen.findByTestId('destination')).toHaveTextContent('/learner/feedback?category=lecture');
  });
  it('keeps the Android download page open instead of resuming a saved review', async () => {
    rememberUnmatchedReview(target); mocks.account = coach;
    render(<App entry="/login?download=android" />);
    expect(await screen.findByRole('heading', { name: 'Get KBC Learn for Android' })).toBeInTheDocument();
    expect(screen.queryByTestId('destination')).not.toBeInTheDocument();
  });
  it('does not route learners or unrelated staff into the coach review', async () => {
    const learner = { ...coach, role: 'learner' as const, subjectType: 'learner' as const, access: undefined, accesses: [] };
    expect(unmatchedReviewFor(learner, target)).toBeNull();
    expect(unmatchedReviewFor({ ...coach, access: 'tutor', accesses: ['tutor'] }, target)).toBeNull();
    mocks.account = learner;
    render(<App entry="/login?attendanceReview=1&seriesId=S1&sessionNumber=11&moduleId=M1" />);
    await waitFor(() => expect(screen.getByTestId('destination')).not.toHaveTextContent('/coach/attendance/unmatched'));
  });
  it('discards expired or arbitrary saved destinations and untrusted query parameters', () => {
    rememberUnmatchedReview('https://outside.example.test');
    expect(pendingUnmatchedReview()).toBeNull();
    rememberUnmatchedReview(target);
    const now = vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 11 * 60_000);
    expect(pendingUnmatchedReview()).toBeNull(); now.mockRestore();
    expect(unmatchedReviewLoginPath({ pathname: '/coach/attendance/unmatched', search: '?seriesId=S1&sessionNumber=11&moduleId=M1&viewAsCoach=other&next=//outside.test' }))
      .toBe('/login?attendanceReview=1&seriesId=S1&sessionNumber=11&moduleId=M1');
    expect(unmatchedReviewLoginPath({ pathname: '/coach/attendance/unmatched', search: '?seriesId=//outside.test&moduleId=M1&sessionNumber=11' })).toBe('/login');
    expect(unmatchedReviewLoginPath({ pathname: '/users', search: '' })).toBe('/login');
  });
});
