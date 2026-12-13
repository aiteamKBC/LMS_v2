import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { authoredWeekPoints } from '@/api/webWeekPoints';
import { authoredStudioWeekPoints, studioPointDraftOptions } from '@/api/studioWeekPoints';
import { useWeekPointDrafts } from './useWeekPointDrafts';
import { WebWeekPointsEditor } from './WebWeekPointsEditor';

vi.mock('@/api/webWeekPoints', () => ({ authoredWeekPoints: vi.fn() }));
vi.mock('@/api/studioWeekPoints', () => {
  const request = vi.fn();
  return { authoredStudioWeekPoints: request, studioPointDraftOptions: { request, namespace: 'studio-week-points', event: 'studio-points-updated', label: 'Studio Points' } };
});
const data = { moduleId: 'M1', weekId: 'W1', editorId: '1', revision: 0, csrfToken: 'test', points: [], activities: [{ id: 'R1', title: 'Reading', type: 'reading' }] };
beforeEach(() => { vi.clearAllMocks(); sessionStorage.clear(); vi.mocked(authoredStudioWeekPoints).mockResolvedValue(data); });
function Editor() {
  const drafts = useWeekPointDrafts('M1', ['W1'], studioPointDraftOptions);
  return <><WebWeekPointsEditor moduleId="M1" weekId="W1" drafts={drafts} studio request={authoredStudioWeekPoints} />
    <button onClick={() => drafts.save('M1', ['W1'])}>Save Studio test</button></>;
}
it('edits only the Studio endpoint/draft namespace and emits only Studio invalidation', async () => {
  const studio = vi.fn(), shared = vi.fn();
  window.addEventListener('studio-points-updated', studio); window.addEventListener('web-points-updated', shared);
  try {
    render(<Editor />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add Point' }));
    const section = within(screen.getByRole('region', { name: 'Studio Points' }));
    fireEvent.change(section.getByRole('textbox', { name: 'Point 1 name' }), { target: { value: 'Approved topic' } });
    fireEvent.click(section.getByRole('checkbox', { name: 'Reading' }));
    expect(sessionStorage.getItem('studio-week-points:M1:W1:1')).toContain('R1');
    expect(sessionStorage.getItem('web-week-points:M1:W1:1')).toBeNull();
    vi.mocked(authoredStudioWeekPoints).mockImplementation(async (m, w, saved) => ({ ...data, revision: 1, points: saved?.points ?? [] }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save Studio test' })); });
    expect(authoredStudioWeekPoints).toHaveBeenLastCalledWith('M1', 'W1', expect.objectContaining({ revision: 0, points: [expect.objectContaining({ title: 'Approved topic', componentIds: ['R1'] })] }));
    expect(authoredWeekPoints).not.toHaveBeenCalled(); expect(studio).toHaveBeenCalledTimes(1); expect(shared).not.toHaveBeenCalled();
  } finally { window.removeEventListener('studio-points-updated', studio); window.removeEventListener('web-points-updated', shared); }
});
it('shows a failed Studio read instead of a successful empty configuration', async () => {
  vi.mocked(authoredStudioWeekPoints).mockRejectedValue(new Error('Migration unavailable'));
  render(<Editor />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Migration unavailable');
  expect(screen.queryByRole('button', { name: 'Add Point' })).not.toBeInTheDocument();
});
