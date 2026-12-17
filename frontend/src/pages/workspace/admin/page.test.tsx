import type { ReactNode } from 'react';
import { cleanup, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import AdminDashboard from './page';

const { account } = vi.hoisted(() => ({ account: { id: 'example', displayName: 'Administrator' } }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account } }) }));
vi.mock('@/components/feature/WorkspaceShell', () => ({
  WorkspaceShell: ({ children, pageSubtitle }: { children: ReactNode; pageSubtitle: ReactNode }) =>
    <><header>{pageSubtitle}</header>{children}</>,
}));
vi.mock('@/api/platformAdmin', () => ({
  fetchPlatformOverview: async () => ({
    accounts: { total: 135, active: 120, byRole: { learner: 91 }, suspended: 3, locked: 2 },
    people: { available: true, learners: 102, apprenticeship: 70, commercial: 32, employers: 17, organisations: 9 },
    curriculum: { available: true, programmes: 5, modules: 21, cohorts: 8 },
    invitations: { pending: 0, expired: 0, failed: 0 }, authActivity: { available: false, failedSignIns24h: 0 },
    documents: { available: false }, delivery: { available: false },
  }),
  fetchAuditLog: async () => ({ results: [] }),
  fetchSystemStatus: async () => ({ configuredCount: 0, totalCount: 0, checks: [] }),
}));

afterEach(cleanup);

it('links each account access count to its own status filter', async () => {
  render(<MemoryRouter><AdminDashboard /></MemoryRouter>);
  const access = within(screen.getByRole('region', { name: 'Account access' }));
  const locked = await access.findByRole('link', { name: /^2 locked accounts\b/i });
  const suspended = access.getByRole('link', { name: /^3 suspended accounts\b/i });
  expect(locked).toHaveAttribute('href', '/admin/users?status=locked');
  expect(suspended).toHaveAttribute('href', '/admin/users?status=suspended');
});

it('shows the learner total once and keeps the separate sign-in role count and links', async () => {
  render(<MemoryRouter><AdminDashboard /></MemoryRouter>);
  const total = await screen.findByText('102');
  expect(total.closest('a')).toHaveAttribute('href', '/users');
  expect(within(screen.getByRole('banner')).queryByText(/102|135|17/)).not.toBeInTheDocument();
  expect(screen.getByText('70 apprenticeship · 32 commercial')).toBeInTheDocument();
  expect(screen.getByText('91').closest('a')).toHaveAttribute('href', '/admin/users?role=learner');
  expect(screen.getByRole('heading', { name: 'Sign-in accounts by role' })).toBeInTheDocument();
  expect(screen.getByText('135').closest('a')).toHaveAttribute('href', '/admin/users');
  expect(screen.getByText('17').closest('a')).toHaveAttribute('href', '/admin/platform-report');
});
