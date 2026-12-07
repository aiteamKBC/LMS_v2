import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { WorkspaceShell } from '../WorkspaceShell';
import { roleNavMap } from '@/mocks/navigation';
import type { SidebarNavItem } from '../Sidebar';
import { AuditWorkspaceShell } from '@/features/audit/AuditWorkspaceShell';
import { learnerNavigation } from '@/pages/workspace/advanced-admin/learnerNavigation';

const { denied, viewer } = vi.hoisted(() => ({
  denied: new Set<string>(),
  viewer: { isAdmin: false, accountRole: null as 'learner' | 'staff' | null },
}));
vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({
    auth: { user: { fullName: 'Workspace User' }, roles: [], account: viewer.accountRole ? { role: viewer.accountRole } : null },
    isAdmin: viewer.isAdmin,
    canSeeNavItem: (id: string) => !denied.has(id),
  }),
}));
vi.mock('@/hooks/useLearnerNavGate', () => ({
  useLearnerNavGate: (_role: string, items: SidebarNavItem[]) => items,
}));
vi.mock('../GlobalSearch', () => ({ GlobalSearch: () => null }));
vi.mock('../CoachViewAsBar', () => ({ CoachViewAsBar: () => null }));
vi.mock('../Header', () => ({
  Header: ({ onToggleMobileSidebar, sidebarSignOut, appearance }: { onToggleMobileSidebar: () => void; sidebarSignOut?: boolean; appearance?: string }) => (
    <button onClick={onToggleMobileSidebar} data-sidebar-signout={sidebarSignOut ? 'true' : undefined} data-appearance={appearance}>Open mobile navigation</button>
  ),
  SignOutConfirmModal: () => <div role="dialog" aria-label="Confirm sign out" />,
}));

function CurrentRoute() {
  const location = useLocation();
  return <output data-testid="route">{location.pathname}{location.search}</output>;
}

function showWorkspace(role: string, initialPath?: string, navItems = roleNavMap[role].items) {
  const config = roleNavMap[role];
  const { container } = render(
    <MemoryRouter initialEntries={[initialPath || config.items.find(item => item.href)?.href || '/']}>
      <WorkspaceShell role={role} roleLabel={config.label} navItems={navItems} pageTitle="Workspace">
        <CurrentRoute />
      </WorkspaceShell>
    </MemoryRouter>,
  );
  const sidebar = screen.getByRole('complementary', { name: `${config.label} sidebar` });
  return {
    sidebar,
    shell: container.querySelector<HTMLElement>('.workspace-shell')!,
    rail: within(sidebar).getByRole('navigation', { name: `${config.label} primary navigation` }),
    panel: document.getElementById(`${role}-secondary-navigation`)!,
  };
}

function usesFullHeightSidebar(role: string) {
  return role === 'learner' || role === 'curriculum' || role === 'advanced-admin';
}

beforeEach(() => {
  denied.clear();
  viewer.isAdmin = false;
  viewer.accountRole = null;
  localStorage.clear();
  sessionStorage.clear();
});

it('uses a separate purple main menu for the selected Advanced Admin learner', () => {
  render(<MemoryRouter initialEntries={['/workspace/advanced-admin/learners/42/reviews']}>
    <WorkspaceShell role="advanced-admin" roleLabel="Advanced Admin" navItems={learnerNavigation(42)} pageTitle="PR & MCM">
      <CurrentRoute />
    </WorkspaceShell>
  </MemoryRouter>);
  const sidebar = screen.getByRole('complementary', { name: 'Advanced Admin sidebar' });
  expect(sidebar).toHaveClass('kbc-learner-sidebar');
  const menu = within(sidebar).getByRole('navigation', { name: 'Advanced Admin primary navigation' });
  expect(within(menu).getAllByRole('link')).toHaveLength(6);
  expect(within(menu).queryByRole('link', { name: 'Evidence & files' })).toBeNull();
  expect(within(menu).queryByRole('link', { name: 'Monthly reports' })).toBeNull();
  expect(within(menu).getByRole('link', { name: 'PR & MCM' })).toHaveAttribute('aria-current', 'page');
  expect(within(menu).getByRole('link', { name: 'Learning & progress' }))
    .toHaveAttribute('href', '/workspace/advanced-admin/learners/42/learning');
  expect(within(sidebar).queryByRole('button', { name: /^(Collapse|Expand) .*navigation$/ })).toBeNull();
});

it.each(['coach', 'learner', 'curriculum'])(
  'shows the shared back button by default in the %s workspace', role => {
    showWorkspace(role);
    expect(screen.getByRole('button', { name: 'Back to previous page' })).toBeVisible();
  },
);

it('does not add the shared back button to other workspaces', () => {
  showWorkspace('admin');
  expect(screen.queryByRole('button', { name: 'Back to previous page' })).toBeNull();
});

it('allows a focused learner page to hide the shared back button explicitly', () => {
  const config = roleNavMap.learner;
  render(
    <MemoryRouter initialEntries={['/learner/onboarding']}>
      <WorkspaceShell role="learner" roleLabel={config.label} navItems={config.items} pageTitle="Onboarding" showBackButton={false}>
        <CurrentRoute />
      </WorkspaceShell>
    </MemoryRouter>,
  );
  expect(screen.queryByRole('button', { name: 'Back to previous page' })).toBeNull();
});

it.each(['commercial', 'apprenticeship'] as const)('highlights Dashboard after opening it from %s Home', kind => {
  const path = `/workspace/learner/${kind}/101/dashboard`;
  const { rail } = showWorkspace('learner', path);
  expect(within(rail).getByRole('link', { name: 'Dashboard' })).toHaveAttribute('href', path);
  expect(within(rail).getByRole('link', { name: 'Dashboard' })).toHaveAttribute('aria-current', 'page');
  expect(within(rail).getByRole('link', { name: 'Home' })).not.toHaveAttribute('aria-current');
});

it('keeps Home active on the learner landing page and Dashboard active on its other route', () => {
  const { rail } = showWorkspace('learner', '/workspace/learner/commercial/101');
  expect(within(rail).getByRole('link', { name: 'Home' })).toHaveAttribute('aria-current', 'page');
  expect(within(rail).getByRole('link', { name: 'Dashboard' })).not.toHaveAttribute('aria-current');
});

it('keeps the alternate learner Dashboard route active', () => {
  const { rail } = showWorkspace('learner', '/workspace/learner/dashboard/commercial/101');
  expect(within(rail).getByRole('link', { name: 'Dashboard' })).toHaveAttribute('aria-current', 'page');
  expect(within(rail).getByRole('link', { name: 'Home' })).not.toHaveAttribute('aria-current');
});

it('offers the view chooser to the signed-in learner using the learner sidebar', () => {
  viewer.accountRole = 'learner';
  const learner = showWorkspace('learner', '/workspace/learner/dashboard');
  expect(within(learner.sidebar).getByRole('link', { name: 'Switch learning view' }))
    .toHaveAttribute('href', '/learning-view');
});

it('groups learner progress pages in the same menu while keeping direct destinations fixed', async () => {
  const { sidebar, rail, panel } = showWorkspace('learner', '/learner/clubs/events');
  expect(sidebar.style.width).toBe('264px');
  expect(sidebar.closest<HTMLElement>('.workspace-shell')?.style.getPropertyValue('--kbc-sidebar-width')).toBe('264px');
  const progressToggle = within(rail).getByRole('button', { name: 'My Progress' });
  const progressWasOpen = progressToggle.getAttribute('aria-expanded') === 'true';
  if (!progressWasOpen) {
    for (const name of ['Monthly Submission', 'Monthly Logs', 'Monthly Coaching Meeting', 'Progress Review', 'Reviews']) {
      expect(within(rail).queryByRole('link', { name })).not.toBeInTheDocument();
    }
  }
  expect(within(rail).getByRole('link', { name: 'Dashboard' })).toHaveAttribute('aria-current', 'page');
  for (const name of ['Readiness', 'Community', 'Help']) {
    expect(within(rail).queryByRole('button', { name })).not.toBeInTheDocument();
  }
  expect(within(rail).queryByRole('link', { name: /training plan/i })).not.toBeInTheDocument();
  expect(panel).toBeNull();
  if (!progressWasOpen) await act(async () => { fireEvent.click(progressToggle); });
  expect(within(sidebar).getAllByRole('link', { name: 'Dashboard' })).toHaveLength(1);
  expect(within(rail).getByRole('button', { name: 'My Progress' })).toHaveAttribute('aria-expanded', 'true');
  const destinations = within(rail).getAllByRole('link').map(link => link.getAttribute('href'));
  for (const name of ['Monthly Submission', 'Monthly Logs', 'Monthly Coaching Meeting', 'Progress Review', 'Reviews', 'Dashboard']) {
    const link = within(rail).getByRole('link', { name });
    await act(async () => { fireEvent.click(link); });
    expect(screen.getByTestId('route')).toHaveTextContent(link.getAttribute('href')!);
    expect(link).toHaveAttribute('aria-current', 'page');
    expect(within(rail).getAllByRole('link').map(item => item.getAttribute('href'))).toEqual(destinations);
  }
  if (!progressWasOpen) {
    await act(async () => { fireEvent.click(within(rail).getByRole('button', { name: 'My Progress' })); });
    expect(within(rail).getByRole('button', { name: 'My Progress' })).toHaveAttribute('aria-expanded', 'false');
    expect(within(rail).queryByRole('link', { name: 'Monthly Logs' })).not.toBeInTheDocument();
  }
  expect(within(rail).getByRole('link', { name: 'Dashboard' })).toBeVisible();
});

it('keeps the learner drawer keyboard accessible and restores focus on close', async () => {
  const { sidebar } = showWorkspace('learner', '/workspace/learner/dashboard');
  const opener = screen.getByRole('button', { name: 'Open mobile navigation' });
  opener.focus();
  fireEvent.click(opener);
  const drawer = document.getElementById('learner-mobile-navigation')!;
  expect(drawer).toHaveAttribute('aria-hidden', 'false');
  expect(document.body.style.overflow).toBe('hidden');
  await waitFor(() => expect(within(drawer).getByRole('button', { name: 'Close navigation' })).toHaveFocus());

  fireEvent.keyDown(document, { key: 'Escape' });
  await waitFor(() => expect(drawer).toHaveAttribute('aria-hidden', 'true'));
  expect(document.body.style.overflow).toBe('');
  expect(opener).toHaveFocus();
  expect(sidebar).toBeInTheDocument();
});

it('gives a workspace borrowing the learner look one working Sign out', () => {
  const { container } = render(
    <MemoryRouter initialEntries={['/employers/8']}>
      <WorkspaceShell role="employer" appearance="learner" roleLabel="Employer" pageTitle="Learners"
        navItems={[{ id: 'employer-portal-learners', label: 'My learners', icon: 'ri-group-line', href: '/employers/8' }]}>
        <CurrentRoute />
      </WorkspaceShell>
    </MemoryRouter>,
  );
  // The sidebar's own Sign out replaces the floating button other workspaces get.
  expect(screen.getByRole('button', { name: 'Open mobile navigation' }))
    .toHaveAttribute('data-sidebar-signout', 'true');
  expect(screen.getByRole('button', { name: 'Open mobile navigation' }))
    .toHaveAttribute('data-appearance', 'learner');
  const sidebar = screen.getByRole('complementary', { name: 'Employer sidebar' });
  const shell = container.querySelector<HTMLElement>('.workspace-shell')!;
  expect(sidebar.style.width).toBe('264px');
  expect(shell.style.getPropertyValue('--kbc-sidebar-width')).toBe('264px');

  expect(within(sidebar).queryByRole('button', { name: /^(Collapse|Expand) .*navigation$/ })).toBeNull();

  fireEvent.click(within(sidebar).getByRole('button', { name: 'Sign out' }));
  expect(screen.getByRole('dialog', { name: 'Confirm sign out' })).toBeInTheDocument();
});

it.each(['/users', '/users/42', '/users/42/wizard/introduction', '/employers/8', '/employers/8/learner/commercial/42'])(
  'retains Enrolment navigation and the updated page styling for an admin on %s', path => {
    viewer.isAdmin = true;
    render(
      <MemoryRouter initialEntries={[path]}>
        <WorkspaceShell role="compliance" roleLabel="Enrolment Officer" navItems={roleNavMap.apprentice.items} pageTitle="Users">
          <CurrentRoute />
        </WorkspaceShell>
      </MemoryRouter>,
    );
    const sidebar = screen.getByRole('complementary', { name: 'Enrolment Officer sidebar' });
    expect(sidebar.closest('.workspace-shell')).toHaveAttribute('data-workspace-role', 'admin');
    expect(sidebar).toHaveAttribute('data-workspace-role', 'compliance');
    expect(within(sidebar).queryByRole('link', { name: 'Dashboard' })).toBeNull();
    expect(within(sidebar).getByRole('link', { name: 'Users' })).toHaveAttribute('href', '/users');
    const menu = within(within(sidebar).getByRole('navigation', { name: 'Enrolment Officer primary navigation' }));
    for (const item of roleNavMap.apprentice.items) {
      expect(menu.getByRole('link', { name: item.label })).toHaveAttribute('href', item.href);
    }
    expect(menu.queryByRole('link', { name: 'Roles' })).toBeNull();
    expect(document.getElementById('compliance-secondary-navigation')).toBeNull();
    expect(screen.getByTestId('route')).toHaveTextContent(path);
  },
);

it('retains enrolment navigation for a non-admin opening the shared directory', () => {
  const { sidebar } = showWorkspace('compliance', '/users');
  expect(sidebar.closest('.workspace-shell')).toHaveAttribute('data-workspace-role', 'compliance');
  expect(screen.queryByRole('complementary', { name: 'Super Admin sidebar' })).toBeNull();
});

it('keeps an administrator in the selected coach workspace', () => {
  viewer.isAdmin = true;
  const { sidebar, rail } = showWorkspace('coach', '/workspace/coach');
  expect(sidebar.closest('.workspace-shell')).toHaveAttribute('data-workspace-role', 'coach');
  expect(within(sidebar).getByRole('img', { name: 'Kent Business College' })).toBeVisible();
  expect(within(rail).getAllByRole('link').slice(0, 3).map(link => link.textContent)).toEqual(['Dashboard', 'Attendance', 'Marking']);
  expect(within(rail).queryByRole('link', { name: 'Notifications' })).toBeNull();
  expect(within(rail).getByRole('button', { name: 'Meetings' })).toBeVisible();
  expect(within(rail).getByRole('link', { name: 'Marking' })).toHaveAttribute('href', '/coach/marking-queue');
  expect(within(rail).queryByRole('link', { name: 'Absence Reports' })).toBeNull();
  expect(within(rail).getByRole('link', { name: 'Marking' }).querySelector('svg')).not.toBeNull();
  expect(within(sidebar).queryByRole('button', { name: 'Open account settings' })).toBeNull();
});

it.each([
  ['admin', '/workspace/admin'],
  ['apprentice', '/users'],
  ['engagement', '/workspace/engagement'],
  ['tutor', '/workspace/tutor'],
  ['auditor', '/workspace/auditor'],
])('uses the original %s menu for an administrator with permanently expanded navigation', (role, path) => {
  viewer.isAdmin = true;
  localStorage.setItem('kbc_sidebar_expanded', '[]');
  const { sidebar, rail, panel } = showWorkspace(role, path);
  const config = roleNavMap[role];
  const controls = Array.from(rail.querySelectorAll(':scope > a, :scope > [data-nav-group] > button'));
  expect(controls).toHaveLength(config.items.length);
  expect(within(sidebar).queryByRole('button', { name: /^(Collapse|Expand) .*navigation$/ })).toBeNull();
  expect(panel).toBeNull();
  expect(sidebar.style.width).toBe('264px');
  for (const item of config.items) {
    expect(within(rail).getByRole(item.children?.length ? 'button' : 'link', { name: item.external ? `${item.label} (opens in a new tab)` : item.label })).toBeVisible();
  }
  fireEvent.mouseLeave(sidebar, { relatedTarget: document.body });
  expect(sidebar.style.width).toBe('264px');
  expect(screen.getByTestId('route')).toHaveTextContent(path);
});

describe.each(Object.keys(roleNavMap))('%s shared workspace sidebar', role => {
  it('keeps navigation expanded even with a saved collapsed preference', () => {
    localStorage.setItem('kbc_sidebar_pinned', 'false');
    for (const key of ['coach', 'learner', 'curriculum', 'advanced_admin']) {
      localStorage.setItem(`kbc_${key}_sidebar_collapsed`, 'true');
    }
    const { sidebar, shell, panel } = showWorkspace(role);
    expect(shell.style.getPropertyValue('--kbc-sidebar-width')).toBe('264px');
    if (role !== 'coach') expect(sidebar.style.width).toBe('264px');
    expect(panel).toBeNull();
    expect(within(sidebar).queryByRole('button', { name: /^(Collapse|Expand) / })).toBeNull();
    fireEvent.mouseLeave(sidebar, { relatedTarget: document.body });
    expect(shell.style.getPropertyValue('--kbc-sidebar-width')).toBe('264px');
  });

  it('keeps role-specific destinations, route highlighting and navigation', async () => {
    const config = roleNavMap[role];
    const item = config.items.find(item => item.children?.length) || config.items[0];
    const destination = item.children?.[0] || item;
    const { sidebar, rail, panel } = showWorkspace(role, destination.href);
    if (role === 'coach') {
      const link = within(rail).getByRole('link', { name: destination.label });
      expect(link).toHaveAttribute('aria-current', 'page');
      fireEvent.click(link);
      expect(screen.getByTestId('route')).toHaveTextContent(destination.href!);
      return;
    }
    if (role === 'learner' && item.children?.length) {
      await act(async () => { fireEvent.click(within(rail).getByRole('button', { name: item.label })); });
    }
    const link = within(rail).getAllByRole('link').find(link => link.getAttribute('href') === destination.href)!;
    expect(link).toHaveAttribute('aria-current', 'page');
    expect(within(rail).getAllByRole(!usesFullHeightSidebar(role) && item.children?.length ? 'button' : 'link')
      .some(item => item.hasAttribute('aria-current'))).toBe(true);
    fireEvent.click(link);
    expect(screen.getByTestId('route')).toHaveTextContent(destination.href!);
  });

  it('closes the mobile drawer after navigation without expanding desktop content', () => {
    const { shell } = showWorkspace(role);
    const drawer = screen.getByLabelText(`${roleNavMap[role].label} mobile navigation`);
    expect(drawer).toHaveAttribute('inert');
    fireEvent.click(screen.getByRole('button', { name: 'Open mobile navigation' }));
    expect(drawer).not.toHaveAttribute('inert');
    fireEvent.click(within(drawer).getAllByRole('link')[0]);
    expect(drawer).toHaveAttribute('inert');
    expect(shell.style.getPropertyValue('--kbc-sidebar-width')).toBe(
      '264px',
    );
  });
});

it('filters restricted groups and children in non-admin workspaces', () => {
  const groups: SidebarNavItem[] = [
    { id: 'restricted-group', label: 'Restricted group', icon: 'ri-lock-line', children: [{ id: 'restricted-page', label: 'Restricted page', icon: 'ri-lock-line', href: '/restricted' }] },
    { id: 'visible-group', label: 'Visible group', icon: 'ri-folder-line', children: [{ id: 'restricted-child', label: 'Restricted child', icon: 'ri-file-line', href: '/restricted-child' }] },
  ];
  denied.add(groups[0].id);
  denied.add(groups[1].children![0].id);
  const { rail } = showWorkspace('coach', undefined, groups);
  expect(within(rail).queryByRole('button', { name: groups[0].label })).toBeNull();
  expect(within(rail).queryByRole('button', { name: groups[1].label })).toBeNull();
  expect(within(rail).queryAllByRole('link').some(link => link.getAttribute('href') === groups[1].children![0].href)).toBe(false);
});

it.each([false, true])('navigates directly to a standalone page without opening a subsidebar (already open: %s)', open => {
  const { sidebar, rail, panel, shell } = showWorkspace('admin', '/workspace/admin');
  if (open) {
    const group = roleNavMap.admin.items.find(item => item.children?.length)!;
    fireEvent.click(within(rail).getByRole('button', { name: group.label }));
    expect(panel).toBeNull();
  }
  const report = within(rail).getByRole('link', { name: 'Platform Report' });
  fireEvent.mouseEnter(report);
  fireEvent.focus(report);
  expect(within(rail).getAllByRole('link', { name: 'Platform Report' })).toHaveLength(1);
  fireEvent.click(report);
  expect(screen.getByTestId('route')).toHaveTextContent('/admin/platform-report');
  expect(panel).toBeNull();
  expect(sidebar.style.width).toBe('264px');
  expect(shell.style.getPropertyValue('--kbc-sidebar-width')).toBe('264px');
});

it('keeps every permitted coach destination in the labelled sidebar for an administrator', () => {
  viewer.isAdmin = true;
  const { sidebar, rail, shell } = showWorkspace('coach', '/workspace/coach');
  expect(shell.style.getPropertyValue('--kbc-sidebar-width')).toBe('264px');
  for (const item of roleNavMap.coach.items) {
    if (item.children?.length) {
      const toggle = within(rail).getByRole('button', { name: item.label });
      fireEvent.click(toggle);
      for (const child of item.children) expect(within(rail).getByRole('link', { name: child.label })).toHaveAttribute('href', child.href);
    } else expect(within(rail).getByRole('link', { name: item.label })).toHaveAttribute('href', item.href);
  }
  fireEvent.mouseLeave(sidebar);
  expect(shell.style.getPropertyValue('--kbc-sidebar-width')).toBe('264px');
  expect(within(rail).getByRole('link', { name: 'Dashboard' })).toHaveAttribute('aria-current', 'page');
});

it.each(['/workspace/coach', '/coach/monthly-coaching'])('opens the restored MCM list while retaining Meetings from %s', initialPath => {
  const { rail } = showWorkspace('coach', initialPath);
  const group = within(rail).getByRole('button', { name: 'Meetings' });
  expect(group).toHaveAttribute('aria-expanded', String(initialPath === '/coach/monthly-coaching'));
  if (initialPath !== '/coach/monthly-coaching') fireEvent.click(group);
  const mcm = within(rail).getByRole('link', { name: 'Monthly Coaching Meeting' });
  expect(mcm.querySelector('svg')).not.toBeNull();
  expect(mcm).toHaveAttribute('href', '/coach/monthly-coaching');
  fireEvent.click(mcm);
  expect(screen.getByTestId('route')).toHaveTextContent('/coach/monthly-coaching');
  expect(mcm).toHaveAttribute('aria-current', 'page');
  expect(within(rail).getByRole('button', { name: 'Meetings' })).toBeVisible();
});

it('honours the MCM navigation restriction without hiding Meetings', () => {
  denied.add('coach-monthly-coaching');
  const { rail } = showWorkspace('coach', '/coach/monthly-coaching');
  fireEvent.click(within(rail).getByRole('button', { name: 'Meetings' }));
  expect(within(rail).queryByRole('link', { name: 'Monthly Coaching Meeting' })).toBeNull();
  expect(within(rail).getByRole('button', { name: 'Meetings' })).toBeVisible();
});

it('opens the separate Review list from the coach Meetings menu', () => {
  const { rail } = showWorkspace('coach', '/coach/reviews');
  const review = within(rail).getByRole('link', { name: 'Review' });
  expect(review).toHaveAttribute('href', '/coach/reviews');
  expect(review).toHaveAttribute('aria-current', 'page');
  expect(within(rail).getByRole('link', { name: 'Progress Reviews' })).toBeVisible();
});

it('uses expanded learner-style navigation for Curriculum and keeps Quality available', () => {
  const { sidebar, shell, rail, panel } = showWorkspace('curriculum', '/curriculum/quality');
  const qualityLink = within(rail).getByRole('link', { name: 'Quality' });

  expect(sidebar).toHaveClass('kbc-learner-sidebar');
  expect(sidebar.style.width).toBe('264px');
  expect(shell.style.getPropertyValue('--kbc-sidebar-width')).toBe('264px');
  expect(panel).toBeNull();
  expect(screen.getByRole('button', { name: 'Open mobile navigation' })).toHaveAttribute('data-sidebar-signout', 'true');
  expect(screen.getByRole('navigation', { name: 'Breadcrumb' })).toHaveClass('learner-step-breadcrumb');
  expect(within(qualityLink).queryByText('Under review')).toBeNull();
  expect(within(qualityLink).queryByText(/coming soon/i)).toBeNull();
  expect(qualityLink.querySelector('.bg-amber-400')).toBeNull();
  expect(qualityLink).toHaveAttribute('href', '/curriculum/quality');

  expect(within(sidebar).queryByRole('button', { name: /^(Collapse|Expand) .*navigation$/ })).toBeNull();
});

it.each([
  ['/curriculum/recordings-hub', 'Recording Quality'],
  ['/curriculum/recordings', 'Tutor session recordings'],
  ['/curriculum/recordings/42', 'Tutor session recordings'],
  ['/curriculum/coaching-recordings', 'Coach meetings'],
  ['/curriculum/coaching-recordings/42', 'Coach meetings'],
  ['/curriculum/quality', 'Quality Assurance'],
  ['/curriculum/quality?view=deep-dive', 'Deep Dive'],
])('opens Recording Quality with only the matching destination selected on %s', (path, label) => {
  localStorage.setItem('kbc_sidebar_expanded', '[]');
  const { rail } = showWorkspace('curriculum', path);
  expect(within(rail).getByRole('button', { name: 'Toggle Recording Quality pages' })).toHaveAttribute('aria-expanded', 'true');
  const links = within(rail).getAllByRole('link').filter(link => link.hasAttribute('aria-current'));
  // Both links retain the canonical destination; only the selected navigation item is current.
  expect(links).toHaveLength(1);
  expect(links[0]).toHaveAccessibleName(label);
});

it('lets Curriculum open each recording destination and toggle the group without changing routes', async () => {
  const { rail } = showWorkspace('curriculum', '/curriculum/quality');
  const group = within(rail).getByRole('button', { name: 'Toggle Recording Quality pages' });
  fireEvent.click(group);
  expect(group).toHaveAttribute('aria-expanded', 'false');
  expect(within(rail).queryByRole('link', { name: 'Tutor session recordings' })).toBeNull();
  expect(screen.getByTestId('route')).toHaveTextContent('/curriculum/quality');
  fireEvent.click(group);
  for (const [name, href] of [
    ['Recording Quality', '/curriculum/recordings-hub'],
    ['Coach meetings', '/curriculum/coaching-recordings'],
    ['Tutor session recordings', '/curriculum/recordings'],
    ['Quality Assurance', '/curriculum/quality'],
    ['Quality Checks', '/curriculum/coaching-recordings/reviews'],
    ['Deep Dive', '/curriculum/quality?view=deep-dive'],
  ]) {
    const link = within(rail).getByRole('link', { name });
    expect(link).toHaveAttribute('href', href);
    await act(async () => { fireEvent.click(link); });
    expect(screen.getByTestId('route')).toHaveTextContent(href);
    expect(link).toHaveAttribute('aria-current', 'page');
  }
});

it('opens the same canonical workspace from Quality Assurance and Quality', async () => {
  const { rail } = showWorkspace('curriculum', '/curriculum/recordings-hub');
  const link = within(rail).getByRole('link', { name: 'Quality Assurance' });
  expect(link).toHaveAttribute('href', '/curriculum/quality');
  expect(link.querySelector('svg')).toHaveClass('lucide-shield-check');
  await act(async () => { fireEvent.click(link); });
  expect(screen.getByTestId('route')).toHaveTextContent('/curriculum/quality');
  expect(link).toHaveAttribute('aria-current', 'page');
  const quality = within(rail).getByRole('link', { name: 'Quality' });
  expect(quality).toHaveAttribute('href', '/curriculum/quality');
  expect(quality).not.toHaveAttribute('aria-current');
});

it.each([
  ['/curriculum/coaching-recordings/reviews?status=draft&type=PR', 'Quality Checks'],
  ['/curriculum/quality/forms?type=PR', 'Quality Checks'],
  ['/curriculum/quality?view=deep-dive', 'Deep Dive'],
])('opens Recording Quality with the quality pages as direct children on %s', (path, label) => {
  localStorage.setItem('kbc_sidebar_expanded', '[]');
  const { rail } = showWorkspace('curriculum', path);
  const group = rail.querySelector('[data-nav-group="curriculum-coaching-recordings"]') as HTMLElement;
  expect(group.parentElement?.closest('[data-nav-group]')).toBeNull();
  expect(rail.querySelector('[data-nav-group="curriculum-quality-assurance"]')).toBeNull();
  expect(within(group).getByRole('button', { name: 'Toggle Recording Quality pages' })).toHaveAttribute('aria-expanded', 'true');
  expect(within(group).getAllByRole('link').map(link => link.textContent)).toEqual(['Recording Quality', 'Tutor session recordings', 'Coach meetings', 'Quality Assurance', 'Quality Checks', 'Deep Dive']);
  const activeLinks = within(rail).getAllByRole('link').filter(link => link.hasAttribute('aria-current'));
  expect(activeLinks).toHaveLength(1);
  expect(activeLinks[0]).toHaveAccessibleName(label);
});

it('opens Recording Quality from the main menu without a duplicate hub entry', async () => {
  const { rail } = showWorkspace('curriculum', '/curriculum/quality');
  const home = within(rail).getByRole('link', { name: 'Recording Quality' });
  expect(home).toHaveAttribute('href', '/curriculum/recordings-hub');
  expect(within(rail).queryByRole('link', { name: 'Recordings hub' })).toBeNull();
  await act(async () => { fireEvent.click(home); });
  expect(screen.getByTestId('route')).toHaveTextContent('/curriculum/recordings-hub');
  expect(home).toHaveAttribute('aria-current', 'page');
  expect(within(rail).getByRole('button', { name: 'Toggle Recording Quality pages' })).toHaveAttribute('aria-expanded', 'true');
});

it('preserves the hub permission without hiding the recording pages', () => {
  denied.add('curriculum-recordings-hub');
  const { rail } = showWorkspace('curriculum', '/curriculum/recordings');
  expect(within(rail).queryByRole('link', { name: 'Recording Quality' })).toBeNull();
  expect(within(rail).getByRole('button', { name: 'Recording Quality' })).toBeVisible();
  expect(within(rail).getByRole('link', { name: 'Tutor session recordings' })).toBeVisible();
});

it('toggles Recording Quality without changing the selected quality page', () => {
  const { rail } = showWorkspace('curriculum', '/curriculum/quality');
  const toggle = within(rail).getByRole('button', { name: 'Toggle Recording Quality pages' });
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(within(rail).queryByRole('link', { name: 'Quality Assurance' })).toBeNull();
  expect(screen.getByTestId('route')).toHaveTextContent('/curriculum/quality');
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  expect(within(rail).getByRole('link', { name: 'Quality Assurance' })).toHaveAttribute('aria-current', 'page');
});

it('keeps the existing Recordings permission gate on the entire group', () => {
  denied.add('curriculum-coaching-recordings');
  const { rail } = showWorkspace('curriculum', '/curriculum/quality');
  expect(within(rail).queryByRole('button', { name: 'Toggle Recording Quality pages' })).toBeNull();
  for (const name of ['Recording Quality', 'Tutor session recordings', 'Coach meetings', 'Quality Assurance', 'Quality Checks', 'Deep Dive']) {
    expect(within(rail).queryByRole('link', { name })).toBeNull();
  }
  expect(within(rail).getByRole('link', { name: 'Quality' })).toBeVisible();
});

it('keeps the Quality Assurance permission gate on its overview and both children', () => {
  denied.add('curriculum-quality-assurance');
  const { rail } = showWorkspace('curriculum', '/curriculum/recordings-hub');
  expect(within(rail).queryByRole('link', { name: 'Quality Assurance' })).toBeNull();
  expect(within(rail).queryByRole('link', { name: 'Quality Checks' })).toBeNull();
  expect(within(rail).queryByRole('link', { name: 'Deep Dive' })).toBeNull();
  expect(within(rail).getByRole('link', { name: 'Coach meetings' })).toBeVisible();
});

it('honours each moved page restriction without hiding the other recording destinations', () => {
  denied.add('curriculum-quality-checks');
  const { rail } = showWorkspace('curriculum', '/curriculum/quality');
  expect(within(rail).queryByRole('link', { name: 'Quality Checks' })).toBeNull();
  expect(within(rail).getByRole('link', { name: 'Quality Assurance' })).toBeVisible();
  expect(within(rail).getByRole('link', { name: 'Deep Dive' })).toBeVisible();
  expect(within(rail).getByRole('link', { name: 'Coach meetings' })).toBeVisible();
});

it.each([
  ['Coach meetings', '/curriculum/coaching-recordings'],
  ['Quality Assurance', '/curriculum/quality'],
  ['Quality Checks', '/curriculum/coaching-recordings/reviews'],
  ['Deep Dive', '/curriculum/quality?view=deep-dive'],
])('opens %s from the mobile menu and closes the drawer', async (name, href) => {
  showWorkspace('curriculum', '/curriculum/recordings');
  fireEvent.click(screen.getByRole('button', { name: 'Open mobile navigation' }));
  const drawer = screen.getByLabelText('Curriculum Designer mobile navigation');
  await act(async () => { fireEvent.click(within(drawer).getByRole('link', { name })); });
  expect(screen.getByTestId('route')).toHaveTextContent(href);
  expect(drawer).toHaveAttribute('aria-hidden', 'true');
});

it.each([
  '/engagement/reports/feedback',
  '/engagement/reports/feedback/create',
  '/engagement/reports/feedback/forms/42/edit',
])('uses the most specific Feedback breadcrumb on %s', path => {
  const config = roleNavMap.engagement;
  render(
    <MemoryRouter initialEntries={[path]}>
      <WorkspaceShell role="engagement" roleLabel={config.label} navItems={config.items} workspaceLabel={config.workspaceLabel} pageTitle="Feedback">
        <CurrentRoute />
      </WorkspaceShell>
    </MemoryRouter>,
  );
  const breadcrumb = screen.getByRole('navigation', { name: 'Breadcrumb' });

  expect(within(breadcrumb).getByRole('link', { name: 'Engagement Command Centre' })).toBeVisible();
  expect(within(breadcrumb).getByRole('link', { name: 'Reports' })).toBeVisible();
  expect(within(breadcrumb).getByText('Feedback')).toBeVisible();
  expect(within(breadcrumb).getAllByText('Reports')).toHaveLength(1);
});

it('keeps the chosen list width when clicking the standalone page that is already active', () => {
  const { sidebar, rail, panel } = showWorkspace('admin', '/admin/platform-report');
  fireEvent.click(within(rail).getByRole('link', { name: 'Platform Report' }));
  expect(panel).toBeNull();
  expect(sidebar.style.width).toBe('264px');
  expect(screen.getByTestId('route')).toHaveTextContent('/admin/platform-report');
});

it('navigates directly when permission filtering leaves a group with no visible children', () => {
  const group: SidebarNavItem = { id: 'reports', label: 'Reports', icon: 'ri-file-chart-line', href: '/reports', children: [
    { id: 'restricted-report', label: 'Restricted report', icon: 'ri-file-chart-line', href: '/reports/restricted' },
  ] };
  group.children!.forEach(child => denied.add(child.id));
  const { rail, panel } = showWorkspace('admin', '/admin/platform-report', [group]);
  fireEvent.click(within(rail).getByRole('link', { name: group.label }));
  expect(screen.getByTestId('route')).toHaveTextContent(group.href!);
  expect(panel).toBeNull();
});

it.each(['/workspace/audit', '/workspace/auditor-copy', '/workspace/auditor-manual', '/workspace/auditor-hours-test'])(
  'keeps the audit sidebar inside its own system at %s', homePath => {
    render(
      <MemoryRouter initialEntries={[`${homePath}#/search`]}>
        <AuditWorkspaceShell homePath={homePath} title="Audit">
          <CurrentRoute />
        </AuditWorkspaceShell>
      </MemoryRouter>,
    );
    const sidebar = screen.getByRole('complementary', { name: 'Auditor sidebar' });
    const rail = within(sidebar).getByRole('navigation', { name: 'Auditor primary navigation' });
    const link = within(rail).getByRole('link', { name: 'Audit' });
    expect(link).toHaveAttribute('href', homePath);
    fireEvent.click(link);
    expect(screen.getByTestId('route')).toHaveTextContent(homePath);
  },
);
