import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { authoredWeekPoints } from '@/api/webWeekPoints';
import { authoredStudioWeekPoints } from '@/api/studioWeekPoints';
import { useWeekPointDrafts } from './useWeekPointDrafts';
import { WebWeekPointsEditor } from './WebWeekPointsEditor';

vi.mock('@/api/webWeekPoints', () => ({ authoredWeekPoints: vi.fn() }));
const data = { moduleId: 'M1', weekId: 'W1', editorId: '1', revision: 3, csrfToken: 'test',
  points: [{ id: 'EMPTY', title: 'Empty Point', componentIds: [] as string[] }, { id: 'P1', title: 'Reading Point', componentIds: ['R1'] }],
  activities: [{ id: 'R1', title: 'Reading', type: 'reading' }] };
beforeEach(() => { vi.clearAllMocks(); sessionStorage.clear(); vi.mocked(authoredWeekPoints).mockResolvedValue(data); });
function Editor() {
  const drafts = useWeekPointDrafts('M1', ['W1']);
  return <><WebWeekPointsEditor moduleId="M1" weekId="W1" drafts={drafts} />
    <button onClick={() => void drafts.save('M1', ['W1']).catch(() => undefined)}>Save test</button></>;
}
it('uses one canonical API, preserves identities, empty Points and memberships while reordering', async () => {
  expect(authoredStudioWeekPoints).toBe(authoredWeekPoints);
  const refresh = vi.fn(); window.addEventListener('web-points-updated', refresh);
  try {
    render(<Editor />);
    const point = within(await screen.findByRole('group', { name: 'Point 2' }));
    fireEvent.click(point.getByRole('button', { name: 'Move up' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Point 1 name' }), { target: { value: 'Updated reading' } });
    vi.mocked(authoredWeekPoints).mockImplementation(async (_m, _w, saved) => ({ ...data, revision: 4, points: saved?.points ?? data.points }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save test' })); });
    expect(authoredWeekPoints).toHaveBeenLastCalledWith('M1', 'W1', expect.objectContaining({ revision: 3,
      points: [{ id: 'P1', title: 'Updated reading', componentIds: ['R1'] }, data.points[0]] }));
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('region', { name: 'Studio Points' })).toBeNull();
  } finally { window.removeEventListener('web-points-updated', refresh); }
});
it('retains failed conflict drafts and independent legacy drafts without applying them', async () => {
  const legacy = JSON.stringify({ revision: 3, points: [{ id: 'OLD', title: 'Old Studio', componentIds: [] }] });
  sessionStorage.setItem('studio-week-points:M1:W1:1', legacy);
  render(<Editor />);
  expect(await screen.findByText(/previous independent Studio draft/)).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Point 1 name' })).toHaveValue('Empty Point');
  fireEvent.change(screen.getByRole('textbox', { name: 'Point 1 name' }), { target: { value: 'Retain edit' } });
  vi.mocked(authoredWeekPoints).mockRejectedValue(new Error('Someone else changed these Points. Reload before saving.'));
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save test' })); });
  expect(screen.getByRole('textbox', { name: 'Point 1 name' })).toHaveValue('Retain edit');
  expect(sessionStorage.getItem('web-week-points:M1:W1:1')).toContain('Retain edit');
  expect(sessionStorage.getItem('studio-week-points:M1:W1:1')).toBe(legacy);
});
it('shows failed reads instead of successful empty configuration', async () => {
  vi.mocked(authoredWeekPoints).mockRejectedValue(new Error('Points unavailable'));
  render(<Editor />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Points unavailable');
  expect(screen.queryByRole('button', { name: 'Add Point' })).not.toBeInTheDocument();
});
