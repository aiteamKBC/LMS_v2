import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import AdminDashboard from './page';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children, pageSubtitle }: { children: React.ReactNode; pageSubtitle: React.ReactNode }) => <><header>{pageSubtitle}</header>{children}</> }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { id: 42, displayName: 'Example Admin' } }, isInitialized: true }) }));
vi.mock('@/api/platformAdmin', () => ({
  fetchPlatformOverview: vi.fn().mockResolvedValue({
    generatedAt: '2026-12-30T12:00:00Z',
    accounts: { available: true, total: 20, active: 17, suspended: 2, locked: 1, neverSignedIn: 3, activeLast30d: 8, liveSessions: 2, byRole: { admin: 2, staff: 3, employer: 5, learner: 10 } },
    invitations: { pending: 3, expired: 0, failed: 0 },
    authActivity: { available: true, signIns24h: 4, failedSignIns24h: 0, distinctSignIns7d: 6, events24h: 9 },
    people: { available: true, learners: 12, apprenticeship: 4, commercial: 8, employers: 5, organisations: 2 },
    curriculum: { available: true, programmes: 2, modules: 7, cohorts: 3 },
    documents: { available: false }, delivery: { available: false },
  }),
  fetchAuditLog: vi.fn().mockResolvedValue({ results: [] }),
  fetchSystemStatus: vi.fn().mockResolvedValue({ checks: [], configuredCount: 0, totalCount: 0 }),
}));

afterEach(() => { cleanup(); localStorage.clear(); });

describe('Super Admin overview', () => {
  it('shows accessible placeholders without loading text in the five account cards', async () => {
    render(<MemoryRouter><AdminDashboard /></MemoryRouter>);
    for (const label of ['Sign-in accounts', 'Active last 30 days', 'Awaiting first sign-in', 'Locked accounts', 'Suspended accounts']) {
      const card = screen.getByRole('link', { name: new RegExp(label, 'i') });
      expect(within(card).getByRole('status', { name: `Loading ${label}` })).toBeInTheDocument();
      expect(card).not.toHaveTextContent('Loading…');
    }
    expect(await screen.findByText('17 able to sign in')).toBeVisible();
  });

  it('keeps the header loading placeholder to a single line until the overview loads', async () => {
    render(<MemoryRouter><AdminDashboard /></MemoryRouter>);
    const placeholder = within(screen.getByRole('banner')).getByRole('status', { name: 'Loading platform records…' });
    expect(placeholder).toHaveClass('kbc-loading-skeleton--text');
    expect(placeholder.querySelectorAll('.kbc-loading-skeleton__line')).toHaveLength(1);
    expect(await within(screen.getByRole('banner')).findByText(/20 sign-in accounts/)).toBeVisible();
  });

  it('shows real metrics in the reference sections and keeps actions usable', async () => {
    render(<MemoryRouter><AdminDashboard /></MemoryRouter>);
    expect(await screen.findByLabelText('20 sign-in accounts')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Locked accounts/ })).toHaveAttribute('href', '/admin/users?status=locked');
    expect(screen.getByRole('link', { name: /Suspended accounts/ })).toHaveAttribute('href', '/admin/users?status=suspended');
    expect(screen.getByRole('heading', { name: 'People and curriculum' })).toBeVisible();
    expect(screen.getByText('Document data unavailable.')).toBeVisible();
    expect(screen.getByRole('link', { name: /Invite new user/ })).toHaveAttribute('href', '/admin/users');
    fireEvent.click(screen.getByRole('button', { name: /Platform issues/ }));
    expect(within(screen.getByRole('region', { name: 'Platform issues' })).getByText(/locked out/)).toBeVisible();
    const events = screen.getByRole('button', { name: /Recent access events/ });
    fireEvent.click(events);
    expect(events).toHaveAttribute('aria-expanded', 'false');
  });
});
