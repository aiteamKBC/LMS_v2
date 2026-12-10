/**
 * The staff edit form reports a curriculum tutor/coach record that did not
 * follow an email/name change, beside the success of the save itself.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { StaffUserRow } from '@/api/staffUsers';

const updateStaffUser = vi.fn();
const toastSuccess = vi.fn();
const toastError = vi.fn();

vi.mock('@/api/staffUsers', async () => {
  const actual = await vi.importActual<typeof import('@/api/staffUsers')>('@/api/staffUsers');
  return { ...actual, updateStaffUser: (...args: unknown[]) => updateStaffUser(...args) };
});

vi.mock('@/hooks/useToast', () => ({
  useToast: () => ({ success: toastSuccess, error: toastError }),
}));

const { EditStaffModal } = await import('../EditStaffModal');

const row = {
  id: '7', name: 'Ada King', email: 'ada@kbc.test', position: 'Admin', subscriptionStatus: 'FullUser',
} as unknown as StaffUserRow;

async function renameAndSave() {
  render(<EditStaffModal row={row} onClose={vi.fn()} onSaved={vi.fn()} />);
  const name = screen.getByPlaceholderText('firstname lastname');
  await userEvent.clear(name);
  await userEvent.type(name, 'Ada Lovelace');
  await userEvent.click(screen.getByRole('button', { name: /Save changes/ }));
}

beforeEach(() => {
  updateStaffUser.mockReset();
  toastSuccess.mockClear();
  toastError.mockClear();
});

describe('EditStaffModal curriculum sync', () => {
  it('saves quietly when the curriculum record followed', async () => {
    updateStaffUser.mockResolvedValue({ name: 'Ada Lovelace', curriculumSync: { updated: ['coaches'], skipped: [], error: null } });
    await renameAndSave();
    expect(updateStaffUser).toHaveBeenCalledWith('7', { username: 'Ada Lovelace' });
    expect(toastSuccess).toHaveBeenCalled();
    expect(toastError).not.toHaveBeenCalled();
  });

  it('reports a curriculum record that was left unchanged', async () => {
    updateStaffUser.mockResolvedValue({
      name: 'Ada Lovelace',
      curriculumSync: { updated: [], skipped: ['Another staff account still uses the old email.'], error: null },
    });
    await renameAndSave();
    expect(toastSuccess).toHaveBeenCalled();
    expect(toastError).toHaveBeenCalledWith('Curriculum record not fully updated', 'Another staff account still uses the old email.');
  });
});
