import { cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { useStudioHome } from './useStudioHome';
import { studioHomeResource } from './studioHomeRead';

const mocks = vi.hoisted(() => ({
  identity: { kind: 'commercial', id: '125' } as { kind: 'commercial' | 'apprenticeship'; id: string } | null,
  weekly: vi.fn(), points: vi.fn(), requestLoad: vi.fn(),
}));
vi.mock('../learning/useStudioLearning', () => ({ useStudioIdentity: () => mocks.identity }));
vi.mock('@/hooks/useWeeklyLearning', () => ({ useWeeklyLearning: mocks.weekly }));
vi.mock('../learning/useStudioPointPlan', () => ({ useStudioPointPlan: mocks.points }));
vi.mock('@/hooks/useLearnerSummaryParam', () => ({ useLearnerSummaryParam: () => { throw new Error('Home must not request summary'); } }));
vi.mock('../reminders/context', () => ({ useStudioReminders: () => ({ requestLoad: mocks.requestLoad }) }));

beforeEach(() => {
  vi.clearAllMocks();
  mocks.identity = { kind: 'commercial', id: '125' };
  mocks.weekly.mockReturnValue({ loading: true, real: null, loadError: '' });
  mocks.points.mockReturnValue({ loading: true, data: null, error: '' });
});
afterEach(cleanup);
const view = () => renderHook(useStudioHome, { wrapper: MemoryRouter });

describe('Home primary read scheduling', () => {
  it('starts Points before weekly resolves and preserves canonical current selection options', () => {
    const { result } = view();
    expect(mocks.weekly).toHaveBeenCalledWith('commercial', '125', true, null, true, true, true, studioHomeResource);
    expect(mocks.points).toHaveBeenCalledWith('commercial', '125', true);
    expect(result.current).not.toHaveProperty('summary');
    expect(mocks.requestLoad).not.toHaveBeenCalled();
  });
  it.each(['success', 'error'])('releases reminders only after both primary reads settle: %s', outcome => {
    const { rerender } = view();
    mocks.weekly.mockReturnValue({ loading: false, real: outcome === 'success' ? {} : null, loadError: outcome === 'error' ? 'Unavailable' : '' });
    rerender();
    expect(mocks.requestLoad).not.toHaveBeenCalled();
    mocks.points.mockReturnValue({ loading: false, data: null, error: 'Unavailable' });
    rerender();
    expect(mocks.requestLoad).toHaveBeenCalledTimes(1);
  });
  it('does not start reads or release reminders without an authorized Studio identity', () => {
    mocks.identity = null;
    view();
    expect(mocks.weekly).toHaveBeenCalledWith(null, undefined, false, null, true, true, true, studioHomeResource);
    expect(mocks.points).toHaveBeenCalledWith(undefined, undefined, false);
    expect(mocks.requestLoad).not.toHaveBeenCalled();
  });
});
