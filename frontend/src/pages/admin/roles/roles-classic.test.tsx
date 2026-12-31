import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import RolesPage from './page';
import PermissionsPage from '../permissions/page';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));
vi.mock('@/api/platformAdmin', () => ({ fetchRoles: vi.fn().mockResolvedValue({
  generatedAt: '2026-12-30T12:00:00Z', permissions: ['accounts.manage'], results: [
    { id: 'admin', name: 'Admin', description: 'Manage accounts', source: 'Example', permissions: ['accounts.manage'], counts: { total: 2, active: 1, invited: 1, suspended: 0 } },
    { id: 'learner', name: 'Learner', description: 'View own record', source: 'Example', permissions: [], counts: { total: 3, active: 3, invited: 0, suspended: 0 } },
  ],
}) }));

afterEach(cleanup);

describe('roles and permissions', () => {
  it('keeps role counts and account links tied to the returned roles', async () => {
    render(<MemoryRouter><RolesPage /></MemoryRouter>);
    const heading = await screen.findByRole('heading', { name: 'Admin' });
    const card = heading.closest('.admin-role-card');
    expect(card).not.toBeNull();
    expect(within(card as HTMLElement).getByRole('link', { name: /View accounts/ })).toHaveAttribute('href', '/admin/users?role=admin');
    expect(within(card as HTMLElement).getByText('Manage accounts')).toBeVisible();
  });

  it('keeps the permission matrix read-only and distinguishes grants', async () => {
    render(<MemoryRouter><PermissionsPage /></MemoryRouter>);
    const matrix = await screen.findByRole('table', { name: 'Permission matrix' });
    expect(within(matrix).getByText('accounts.manage')).toBeVisible();
    expect(within(matrix).getByRole('img', { name: 'Granted' })).toBeInTheDocument();
    expect(within(matrix).getByRole('img', { name: 'Not granted' })).toBeInTheDocument();
    expect(within(matrix).queryByRole('checkbox')).not.toBeInTheDocument();
  });
});
