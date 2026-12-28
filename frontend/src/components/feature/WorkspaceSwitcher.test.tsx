import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useAuth } from '@/hooks/useAuth';
import { WorkspaceSwitcher } from './WorkspaceSwitcher';
import ChooseWorkspacePage from '@/pages/choose-workspace/page';
import { activeWorkspace, grantedWorkspacesFor, PORTAL_WORKSPACES, workspacesFor } from '@/lib/portalWorkspaces';
import type { AuthUser } from '@/api/auth';

vi.mock('@/hooks/useAuth', () => ({ useAuth: vi.fn() }));
const admin = { role: 'admin', access: 'super-admin', accessHome: '/workspace/admin', displayName: 'Sample Admin', accessWorkspaces: [{ access: 'super-admin', home: '/workspace/admin' }] } as AuthUser;
function identity(account: AuthUser, isAdmin: boolean) {
  vi.mocked(useAuth).mockReturnValue({ auth: { isAuthenticated: true, account }, isAdmin, logout: vi.fn() } as unknown as ReturnType<typeof useAuth>);
}
function Location() { return <output aria-label="Destination">{useLocation().pathname}</output>; }
beforeEach(() => identity(admin, true));

describe('Quality Hub workspace integration', () => {
  it('appears in the existing super admin Workspaces menu and navigates to its own workspace', () => {
    render(<MemoryRouter initialEntries={['/workspace/admin']}><WorkspaceSwitcher /><Location /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Workspaces' }));
    fireEvent.click(screen.getByRole('menuitem', { name: /Quality Hub/ }));
    expect(screen.getByLabelText('Destination')).toHaveTextContent('/workspace/quality-hub');
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });
  it('marks Quality Hub active and can switch back to Super Admin', () => {
    render(<MemoryRouter initialEntries={['/workspace/quality-hub']}><WorkspaceSwitcher /><Location /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Workspaces' }));
    const menu = screen.getByRole('menu');
    expect(within(menu).getByRole('menuitem', { name: /Quality Hub/ })).toHaveAttribute('aria-current', 'true');
    fireEvent.click(within(menu).getByRole('menuitem', { name: /Super Admin/ }));
    expect(screen.getByLabelText('Destination')).toHaveTextContent('/workspace/admin');
  });
  it('shows Quality Hub on the admin workspace chooser even with one server grant', () => {
    render(<MemoryRouter initialEntries={['/choose-workspace']}><ChooseWorkspacePage /><Location /></MemoryRouter>);
    expect(screen.getByRole('heading', { name: 'Choose your workspace' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Quality Hub/ }));
    expect(screen.getByLabelText('Destination')).toHaveTextContent('/workspace/quality-hub');
  });
  it('keeps staff limited to their granted workspaces', () => {
    const staff = { ...admin, role: 'staff', access: 'coach', accessWorkspaces: [{ access: 'coach', home: '/workspace/coach' }, { access: 'tutor', home: '/workspace/tutor' }] } as AuthUser;
    identity(staff, false);
    render(<MemoryRouter><WorkspaceSwitcher /><ChooseWorkspacePage /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Workspaces' }));
    expect(screen.queryByRole('menuitem', { name: /Quality Hub/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Quality Hub/ })).not.toBeInTheDocument();
    expect(grantedWorkspacesFor(staff).map(row => row.slug)).toEqual(['coach', 'tutor']);
  });
  it('does not offer Quality Hub as a public demo or change personal learner destinations', () => {
    expect(PORTAL_WORKSPACES.find(row => row.slug === 'quality-hub')?.demoEmail).toBeNull();
    expect(activeWorkspace('/workspace/quality-hub')?.slug).toBe('quality-hub');
    expect(workspacesFor(null).some(row => row.slug === 'learner')).toBe(false);
    expect(workspacesFor({ learnerRecordId: 999, learnerRecordKind: 'apprenticeship' }).find(row => row.slug === 'learner')?.path).toBe('/workspace/learner/apprenticeship/999');
  });
});
