import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { fetchLearnerDetail, type LearnerDetail } from '@/api/learnerDetail';
import { PointOrientation } from './PointOrientation';
import type { PointActivity } from './workspace';

vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: vi.fn() }));
const guide: PointActivity = { id: 'GUIDE', title: 'Guide', type: 'reading', isQuiz: false, status: 'not-started', expectedHours: 0, actualHours: 0, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [] };
const identity = { kind: 'commercial', id: '125' } as const;
function detail(moduleId = 'M1', weekId = 'W1'): LearnerDetail {
  return { id: '125', components: [{ componentId: 'GUIDE', moduleId, weekId, contentHtml: '<h3>Learning outcomes</h3><p>Authored outcome.</p><script>bad()</script>' }] } as LearnerDetail;
}
afterEach(() => { cleanup(); vi.clearAllMocks(); });
describe('Point orientation', () => {
  it('renders the assigned guide through the existing sanitized authored renderer without mounting a learning lifecycle', async () => {
    vi.mocked(fetchLearnerDetail).mockResolvedValue(detail());
    const view = render(<PointOrientation identity={identity} guide={guide} moduleId="M1" weekId="W1" />);
    expect(await screen.findByText('Authored outcome.')).toBeVisible();
    expect(view.container.querySelector('script')).toBeNull();
    expect(screen.queryByText(/have not been authored/)).toBeNull();
    expect(fetchLearnerDetail).toHaveBeenCalledWith('commercial', '125', { componentId: 'GUIDE', revalidate: false });
  });
  it.each([['M2', 'W1'], ['M1', 'W2']])('rejects a guide from another owner: %s/%s', async (moduleId, weekId) => {
    vi.mocked(fetchLearnerDetail).mockResolvedValue(detail(moduleId, weekId));
    render(<PointOrientation identity={identity} guide={guide} moduleId="M1" weekId="W1" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be verified');
    expect(screen.queryByText('Authored outcome.')).toBeNull();
  });
  it('ignores a response after leaving the guide', async () => {
    let resolve!: (value: LearnerDetail) => void;
    vi.mocked(fetchLearnerDetail).mockReturnValue(new Promise(done => { resolve = done; }));
    const view = render(<PointOrientation identity={identity} guide={guide} moduleId="M1" weekId="W1" />);
    view.unmount(); await act(async () => resolve(detail()));
    expect(screen.queryByText('Authored outcome.')).toBeNull();
  });
});
