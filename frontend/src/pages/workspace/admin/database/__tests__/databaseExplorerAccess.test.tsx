import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import type { AuthUser } from '@/api/auth';
import { RequireAuth } from '@/components/feature/RequireAuth';
import DatabaseExplorerPage from '../page';

const session = vi.hoisted(() => ({
  auth: { account: null as AuthUser | null, isAuthenticated: false },
  isInitialized: true,
  initializationError: null,
  retryInitialization: vi.fn(),
}));

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => session }));
vi.mock('@/components/feature/WorkspaceShell', () => ({
  WorkspaceShell: ({ children }: { children: ReactNode }) => <main>{children}</main>,
}));
// These unrelated learner gates are not part of the admin documentation feature.
// The session and role checks remain the actual production RequireAuth code.
vi.mock('@/features/old-otjh/hooks', () => ({
  OldOtjhGate: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('@/components/feature/LearnerProgrammeGate', () => ({
  LearnerProgrammeGate: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('@/components/feature/FirstSessionGate', () => ({
  FirstSessionGate: ({ children }: { children: ReactNode }) => children,
}));

const forbiddenFetch = vi.fn(() => { throw new Error('Static Explorer must not fetch data.'); });

function account(role: AuthUser['role'], access?: string): AuthUser {
  return {
    id: 7, email: 'synthetic@example.test', displayName: 'Synthetic account', role,
    subjectType: role === 'learner' || role === 'employer' ? role : 'staff',
    subjectId: 12, hasPassword: true, lastLoginAt: null, permissions: [], access,
  };
}

function Destination() {
  return <output data-testid="destination">{useLocation().pathname}</output>;
}

function show(path = '/workspace/admin/database') {
  render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route element={<RequireAuth />}>
      <Route path="/workspace/admin/database" element={<DatabaseExplorerPage />} />
      <Route path="/workspace/admin/database/:groupId" element={<DatabaseExplorerPage />} />
    </Route>
    <Route path="*" element={<Destination />} />
  </Routes></MemoryRouter>);
}

beforeEach(() => {
  session.auth.account = null;
  session.auth.isAuthenticated = false;
  session.isInitialized = true;
  forbiddenFetch.mockClear();
  vi.stubGlobal('fetch', forbiddenFetch);
});

afterEach(() => {
  cleanup();
  expect(forbiddenFetch).not.toHaveBeenCalled();
  vi.unstubAllGlobals();
});

describe('Database Explorer actual session and role boundary', () => {
  it.each([
    ['/workspace/admin/database', 'Database'],
    ['/workspace/admin/database/week-templates-calendar', 'Week Templates and Calendar'],
  ])('allows a real admin account at %s without database requests', (path, heading) => {
    session.auth.account = account('admin', 'super-admin');
    show(path);
    expect(screen.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    expect(screen.getByText(/Counts are not live database totals/)).toBeVisible();
  });

  it.each(['/workspace/admin/database', '/workspace/admin/database/reviews'])(
    'does not treat a demo authenticated flag as a session at %s', path => {
      session.auth.isAuthenticated = true;
      show(path);
      expect(screen.getByTestId('destination')).toHaveTextContent('/login');
      expect(screen.queryByText(/Counts are not live database totals/)).toBeNull();
    },
  );

  it.each([
    ['staff', 'curriculum'],
    ['learner', undefined],
    ['employer', undefined],
    ['staff', 'advanced-admin'],
    ['admin', 'advanced-admin'],
  ] as const)('keeps %s / %s outside the Explorer', (role, access) => {
    session.auth.account = account(role, access);
    show('/workspace/admin/database/reviews');
    expect(screen.getByTestId('destination').textContent).not.toContain('/workspace/admin/database');
    expect(screen.queryByText(/Counts are not live database totals/)).toBeNull();
    expect(screen.queryByText('review_instances')).toBeNull();
  });

  it('waits for session initialization without rendering the catalogue', () => {
    session.isInitialized = false;
    show();
    expect(screen.getByLabelText('Loading page')).toBeVisible();
    expect(screen.queryByText(/Counts are not live database totals/)).toBeNull();
    expect(screen.queryByTestId('destination')).toBeNull();
  });
});
