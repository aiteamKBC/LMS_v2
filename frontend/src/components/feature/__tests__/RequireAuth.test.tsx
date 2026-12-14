import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { RequireAuth } from '../RequireAuth';

const session = vi.hoisted(() => ({
  auth: { account: null as null | { role: 'learner' | 'staff'; access?: string; accessHome?: string; subjectId?: number }, isAuthenticated: false },
  isInitialized: false,
  initializationError: null as string | null,
  retryInitialization: vi.fn(),
}));

vi.mock("@/hooks/useAuth", () => ({ useAuth: () => session }));
vi.mock('@/features/old-otjh/hooks', () => ({
  OldOtjhGate: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('../LearnerProgrammeGate', () => ({
  LearnerProgrammeGate: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('../FirstSessionGate', () => ({
  FirstSessionGate: ({ children }: { children: ReactNode }) => children,
}));

function LoginDestination() {
  const location = useLocation();
  return <><h1>Login destination</h1><output data-testid="login-state">{JSON.stringify(location.state)}</output></>;
}

function ProtectedContent() {
  const location = useLocation();
  return <><h1>Protected content</h1><output data-testid="protected-path">{location.pathname}</output></>;
}

function renderGate(path: string) {
  return render(<MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/login" element={<LoginDestination />} />
      <Route element={<RequireAuth />}>
        <Route path="*" element={<ProtectedContent />} />
      </Route>
    </Routes>
  </MemoryRouter>);
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  session.isInitialized = false;
  session.initializationError = null;
  session.auth.isAuthenticated = false;
  session.auth.account = null;
  session.retryInitialization.mockClear();
});

describe('RequireAuth after integrating the record loading shell', () => {
  it.each(['/learner', '/learner/my-learning', '/workspace/learner', '/workspace/learner/dashboard'])(
    'preserves the learner loading theme at %s while the session is pending', path => {
      renderGate(path);
      expect(screen.getByLabelText('Loading page')).toHaveAttribute('data-workspace-role', 'learner');
      expect(screen.queryByRole('heading')).toBeNull();
    },
  );

  it.each([
    ['/old-otjh/months', 'Loading monthly records'],
    ['/old-otjh/months/', 'Loading monthly records'],
    ['/old-otjh/months/7', 'Loading monthly report'],
  ])('shows the record loading shell at %s', (path, label) => {
    renderGate(path);
    expect(screen.getByRole('status', { name: label })).toHaveAttribute('aria-busy', 'true');
    expect(screen.queryByRole('heading')).toBeNull();
  });

  it('keeps the generic shell for staff pages', () => {
    renderGate('/curriculum');
    expect(screen.getByLabelText('Loading page')).not.toHaveAttribute('data-workspace-role');
  });

  it('omits the temporary sidebar while the coach session is pending', () => {
    const { container } = renderGate('/workspace/coach');
    expect(screen.getByLabelText('Loading page')).toHaveAttribute('data-workspace-role', 'coach');
    expect(container.querySelector('[style*="width"]')).toBeNull();
  });

  it('keeps session failures retryable without redirecting to login', () => {
    session.isInitialized = true;
    session.initializationError = 'We could not check your session.';
    renderGate('/learner/my-learning');
    expect(screen.getByRole('alert')).toHaveTextContent(session.initializationError);
    expect(screen.queryByText('Protected content')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(session.retryInitialization).toHaveBeenCalledOnce();
  });

  it('requires a real account without retaining the old page as a login destination', () => {
    session.isInitialized = true;
    session.auth.isAuthenticated = true;
    renderGate('/learner/my-learning?module=7');
    expect(screen.getByRole('heading')).toHaveTextContent('Login destination');
    expect(screen.getByTestId('login-state')).toHaveTextContent('null');
    expect(screen.queryByText('Protected content')).toBeNull();
  });

  it('allows a learner to open Studio directly', () => {
    session.isInitialized = true;
    session.auth.account = { role: 'learner', subjectId: 42 };
    renderGate('/studio/calendar');
    expect(screen.getByTestId('protected-path')).toHaveTextContent('/studio/calendar');
  });

  it('allows an authenticated learner activity destination when a new tab has no view selection', () => {
    session.isInitialized = true;
    session.auth.account = { role: 'learner', subjectId: 42 };
    expect(sessionStorage.getItem('kbc.learning-view')).toBeNull();
    renderGate('/learner/component/commercial/42/READ-1');
    expect(screen.getByTestId('protected-path')).toHaveTextContent('/learner/component/commercial/42/READ-1');
    expect(sessionStorage.getItem('kbc.learning-view')).toBeNull();
  });

  it('redirects a non-learner away from Studio without a loop', () => {
    session.isInitialized = true;
    session.auth.account = { role: 'staff', subjectId: 1, access: 'coach', accessHome: '/workspace/coach' };
    renderGate('/studio');
    expect(screen.getByTestId('protected-path')).toHaveTextContent('/workspace/coach');
  });
});
