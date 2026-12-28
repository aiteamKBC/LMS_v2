import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';
import UsersListPage from './page';
import type { UserListRow } from './types';

vi.mock('./presentation/EnrolmentWorkspaceShell', () => ({
  EnrolmentWorkspaceShell: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ isAdmin: false }) }));
vi.mock('@/api/staffUsers', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/staffUsers')>(),
  fetchStaffUsers: async () => [],
}));
vi.mock('@/api/employers', () => ({ listEmployers: async () => ({ results: [] }) }));
vi.mock('@/api/attendanceLectures', () => ({ fetchAttendanceModes: async () => ({ available: true, modes: {} }) }));
vi.mock('@/api/curriculum', () => ({ fetchProgrammes: async () => [] }));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function openDirectory(access: UserListRow['lmsAccess'], fail = false) {
  // Vite auto-imports this for the directory pagination in production.
  vi.stubGlobal('AppIcon', AppIcon);
  const user = userEvent.setup();
  const row: UserListRow = {
    id: '21', uuid: null, name: 'Example learner', email: 'learner@example.invalid', source: 'commercial',
    type: 'User', group: 'Sample group', subscriptionStatus: 'FullUser', subscriptionVerified: true,
    learningPlan: true, hasAccount: true, hasSignedIn: false, lmsAccess: access,
  };
  const write = vi.fn(async (url: string, init: RequestInit) => {
    if (fail) return Response.json({ error: 'Access already changed.' }, { status: 409 });
    const { action } = JSON.parse(String(init.body));
    return Response.json({ id: '21', lmsAccess: action === 'suspend' ? 'suspended' : 'enabled' });
  });
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/learner_api/enrolment-users/') return Response.json({ results: [row] });
    return write(url, init);
  }));
  render(<MemoryRouter initialEntries={['/users']}><UsersListPage /></MemoryRouter>);
  const more = await screen.findByRole('button', { name: 'More actions for Example learner' });
  await user.click(more);
  return { user, more, write };
}

describe('Enrolment learner sign-in', () => {
  it('confirms the learner and reason, then toggles access without archiving or re-inviting', async () => {
    const { user, more, write } = await openDirectory('enabled');
    await user.click(screen.getByRole('button', { name: 'Suspend LMS access' }));
    const dialog = within(screen.getByRole('dialog'));
    expect(dialog.getByText('learner@example.invalid')).toBeVisible();
    const confirm = dialog.getByRole('button', { name: 'Suspend LMS access' });
    expect(confirm).toBeDisabled();
    await user.selectOptions(dialog.getByLabelText('Reason for suspension'), 'payment');
    expect(write).not.toHaveBeenCalled();
    await user.click(confirm);
    expect(write).toHaveBeenCalledWith('/learner_api/enrolment-users/21/access/', expect.objectContaining({
      method: 'POST', credentials: 'include', headers: expect.objectContaining({ 'X-Requested-With': 'XMLHttpRequest' }),
      body: JSON.stringify({ action: 'suspend', reason: 'payment' }),
    }));
    expect(await screen.findByText('LMS suspended')).toBeVisible();
    await user.click(more);
    expect(screen.queryByRole('button', { name: /Send invitation|Copy invitation/ })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Restore LMS access' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Restore LMS access' }));
    expect(write).toHaveBeenCalledTimes(2);
    expect(write.mock.calls[1][1].body).toBe(JSON.stringify({ action: 'restore' }));
    expect(screen.queryByText('LMS suspended')).toBeNull();
    await user.click(more);
    expect(screen.getByRole('button', { name: 'Send invitation' })).toBeVisible();
  });

  it('keeps the suspension visible on failure and supports keyboard dismissal', async () => {
    const { user } = await openDirectory('suspended', true);
    await user.click(screen.getByRole('button', { name: 'Restore LMS access' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Restore LMS access' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Access already changed.');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByText('LMS suspended')).toBeVisible();
  });

  it('offers no change when access was not granted for this row', async () => {
    await openDirectory(undefined);
    expect(screen.queryByRole('button', { name: /^(Suspend|Restore) LMS access$/ })).toBeNull();
  });

  it('allows restoring an existing suspension and sends nothing when cancelled', async () => {
    const { user, write } = await openDirectory('suspended');
    await user.click(screen.getByRole('button', { name: 'Restore LMS access' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    expect(write).not.toHaveBeenCalled();
    expect(screen.getByText('LMS suspended')).toBeVisible();
  });
});
