import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { Sidebar, type SidebarNavItem } from './Sidebar';

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({
  auth: { user: null },
  canSeeNavItem: (id: string) => id !== 'restricted',
  logout: vi.fn(),
}) }));

const items: SidebarNavItem[] = [
  { id: 'home', label: 'Dashboard', icon: 'ri-dashboard-line', href: '/home' },
  { id: 'group', label: 'Accounts', icon: 'ri-user-line', children: [
    { id: 'visible', label: 'Visible accounts', icon: 'ri-user-line', href: '/accounts' },
    { id: 'restricted', label: 'Restricted', icon: 'ri-lock-line', href: '/restricted' },
  ] },
];

afterEach(() => { cleanup(); localStorage.clear(); });

describe('workspace sidebar branding', () => {
  it('retains admin navigation permissions, disclosure and accessible branding', () => {
    render(<MemoryRouter initialEntries={['/home']}><Sidebar role="admin" roleLabel="Super Admin" navItems={items} mobileOpen={false} onCloseMobile={() => {}} /></MemoryRouter>);
    const sidebar = screen.getByLabelText('Super Admin sidebar');
    expect(within(sidebar).getByAltText('Kent Business College')).toHaveAttribute('src', '/assets/kbc-sidebar-logo.svg');
    expect(within(sidebar).getByRole('link', { name: 'Dashboard' })).toHaveAttribute('aria-current', 'page');
    expect(within(sidebar).queryByText('Restricted')).not.toBeInTheDocument();
    const group = within(sidebar).getByRole('button', { name: /Accounts/ });
    expect(group).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(group);
    expect(group).toHaveAttribute('aria-expanded', 'false');
    expect(within(sidebar).queryByRole('link', { name: 'Visible accounts' })).not.toBeInTheDocument();
  });

  it('retains the existing logo in the curriculum workspace', () => {
    render(<MemoryRouter><Sidebar role="curriculum" roleLabel="Curriculum" navItems={items} mobileOpen={false} onCloseMobile={() => {}} /></MemoryRouter>);
    expect(within(screen.getByLabelText('Curriculum sidebar')).getByAltText('Kent Business College')).toHaveAttribute('src', '/assets/kbc-sidebar-logo.svg');
  });
});
