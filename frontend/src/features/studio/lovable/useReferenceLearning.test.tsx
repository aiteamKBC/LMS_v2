import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import type { ReactNode } from 'react';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { readLearnerJson } from '@/api/learnerRead';
import type { WeeklyLearningResponse } from '@/api/weeklyLearning';
import { useReferenceLearning } from './useReferenceLearning';
import { StudioEligibilityContext } from '@/features/learning-view/StudioEligibilityContext';

const session = vi.hoisted(() => ({ learnerType: 'commercial' }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: {
  role: 'learner', subjectId: 101, learnerType: session.learnerType,
} } }) }));
vi.mock('../learning/useStudioPointPlan', () => ({ useStudioPointPlan: () => ({ data: null, loading: false }) }));
vi.mock('@/api/learnerRead', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/learnerRead')>(), readLearnerJson: vi.fn(),
}));

function response(number: number): WeeklyLearningResponse {
  const id = `slot:M1:${number}`;
  return {
    modules: [{ id: 'M1', title: 'Assigned module' }],
    weeks: [{ id, moduleId: 'M1', weekId: `W${number}`, slotNumber: number, weekNumber: number,
      kind: 'live-session', title: `Week ${number}`, startDate: '2026-12-01', endDate: '2026-12-07',
      status: 'current', progress: 0, completedActivities: 0, totalActivities: 0,
      attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] }],
    selectedWeek: { weekId: id, introduction: '', learningOutcomes: [], liveSession: null, activities: [],
      summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 0, untimedActivities: 0 } },
  };
}
const path = (number: number) => `/studio/week/M1/slot%3AM1%3A${number}`;
function wrapper({ children }: { children: ReactNode }) {
  return <MemoryRouter initialEntries={[path(1)]}>{children}</MemoryRouter>;
}
function mount() {
  const renders: { weekId?: string; selected?: string; loading: boolean; error: string | null }[] = [];
  const hook = renderHook(() => {
    const learning = useReferenceLearning();
    const navigate = useNavigate();
    renders.push({ weekId: learning.weekId, selected: learning.weekly.real?.selectedWeek?.weekId,
      loading: learning.weekly.loading, error: learning.weekly.loadError });
    return { ...learning, navigate };
  }, { wrapper });
  return { ...hook, renders };
}
function pendingRead() {
  let resolve!: (value: WeeklyLearningResponse) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<WeeklyLearningResponse>((done, fail) => { resolve = done; reject = fail; });
  vi.mocked(readLearnerJson).mockReturnValueOnce(promise);
  return { resolve, reject };
}

beforeEach(() => {
  clearAllCachedResources(); vi.clearAllMocks();
  session.learnerType = 'commercial';
  vi.mocked(readLearnerJson).mockResolvedValue(response(1));
});
afterEach(() => { cleanup(); clearAllCachedResources(); });

it('keys home and navigation requests by the server-verified current module', async () => {
  const { result } = renderHook(() => useReferenceLearning(), { wrapper: ({ children }) =>
    <MemoryRouter initialEntries={['/studio']}><StudioEligibilityContext.Provider value="M1">{children}</StudioEligibilityContext.Provider></MemoryRouter> });
  await waitFor(() => expect(result.current.weekly.real?.selectedWeek).toBeTruthy());
  expect(readLearnerJson).toHaveBeenCalledWith('/learner_api/weekly-presentation/commercial/101/?preferCurrent=1&moduleId=M1', { revalidate: true, ttlMs: 0 });
  expect(vi.mocked(readLearnerJson).mock.calls.every(([url]) => String(url).includes('moduleId=M1'))).toBe(true);
});

it('loads current-module navigation only when requested and reuses it on reopening', async () => {
  const first = pendingRead();
  const { result } = mount();
  expect(readLearnerJson).toHaveBeenCalledTimes(1);
  const loaded = { ...response(1), modules: [...response(1).modules, { id: 'OTHER', title: 'Another assigned module' }] };
  vi.mocked(readLearnerJson).mockResolvedValue(loaded);
  await act(async () => first.resolve(loaded));
  expect(result.current.weekly.real).not.toBeNull();
  expect(readLearnerJson).toHaveBeenCalledTimes(1);
  act(() => result.current.requestMenu());
  await waitFor(() => expect(result.current.navigation.real).not.toBeNull());
  expect(readLearnerJson).toHaveBeenCalledTimes(2);
  expect(readLearnerJson).toHaveBeenLastCalledWith('/learner_api/weekly-presentation/commercial/101/?preferCurrent=1', { revalidate: true, ttlMs: 0 });
  act(() => result.current.requestMenu(false));
  act(() => result.current.requestMenu());
  expect(result.current.navigation.loading).toBe(false);
  expect(readLearnerJson).toHaveBeenCalledTimes(2);
});

it.each(['commercial', 'apprenticeship'])('reports loading on every render while switching weeks within a module (%s)', async kind => {
  session.learnerType = kind;
  const { result, renders } = mount();
  await waitFor(() => expect(result.current.weekly.real?.selectedWeek?.weekId).toBe('slot:M1:1'));
  const pending = pendingRead();
  act(() => result.current.navigate(path(2)));
  const transition = renders.filter(render => render.weekId === 'slot:M1:2');
  expect(transition.length).toBeGreaterThan(0);
  expect(transition.every(render => render.loading && !render.selected && !render.error)).toBe(true);
  await act(async () => pending.resolve(response(2)));
  expect(result.current.weekly.real?.selectedWeek?.weekId).toBe('slot:M1:2');
  expect(result.current.weekly.loading).toBe(false);
  // Only the selected weeks; the closed menu does not warm another Home read.
  expect(readLearnerJson).toHaveBeenCalledTimes(2);
  act(() => result.current.navigate(path(1)));
  // A saved administrator policy may have changed since this week was last
  // opened. Do not show the previous optional rows before revalidation.
  expect(result.current.weekly.real).toBeNull();
  expect(result.current.weekly.loading).toBe(true);
  await waitFor(() => expect(result.current.weekly.real?.selectedWeek?.weekId).toBe('slot:M1:1'));
  expect(readLearnerJson).toHaveBeenCalledTimes(3);
});

it.each(['commercial', 'apprenticeship'])('does not warm navigation on a direct reading link (%s)', async kind => {
  session.learnerType = kind;
  const { result } = renderHook(() => useReferenceLearning(), { wrapper: ({ children }) =>
    <MemoryRouter initialEntries={[`${path(1)}?activity=READING`]}><StudioEligibilityContext.Provider value="M1">{children}</StudioEligibilityContext.Provider></MemoryRouter> });
  await waitFor(() => expect(result.current.weekly.real).not.toBeNull());
  expect(readLearnerJson).toHaveBeenCalledTimes(1);
  expect(String(vi.mocked(readLearnerJson).mock.calls[0][0])).toContain('preferCurrent=0');
  expect(result.current.navigation.real).toBeNull();
});

it('stops background navigation refreshes when the menu is closed', async () => {
  const { result } = mount();
  await waitFor(() => expect(result.current.weekly.real).not.toBeNull());
  act(() => result.current.requestMenu());
  await waitFor(() => expect(result.current.navigation.real).not.toBeNull());
  act(() => result.current.requestMenu(false));
  clearAllCachedResources(); vi.mocked(readLearnerJson).mockClear();
  act(() => window.dispatchEvent(new Event('focus')));
  await waitFor(() => expect(readLearnerJson).toHaveBeenCalledTimes(1));
  expect(String(vi.mocked(readLearnerJson).mock.calls[0][0])).toContain('preferCurrent=0');
});

it('ignores an older week response after rapid navigation', async () => {
  const { result } = mount();
  await waitFor(() => expect(result.current.weekly.real).not.toBeNull());
  const second = pendingRead();
  act(() => result.current.navigate(path(2)));
  const third = pendingRead();
  act(() => result.current.navigate(path(3)));
  await act(async () => third.resolve(response(3)));
  await act(async () => second.resolve(response(2)));
  expect(result.current.weekly.real?.selectedWeek?.weekId).toBe('slot:M1:3');
  expect(result.current.weekly.loadError).toBeNull();
});

it('keeps genuine failures retryable and does not carry errors into another week', async () => {
  const { result, renders } = mount();
  await waitFor(() => expect(result.current.weekly.real).not.toBeNull());
  const failed = pendingRead();
  act(() => result.current.navigate(path(2)));
  await act(async () => failed.reject(new Error('Could not load this week.')));
  expect(result.current.weekly.loadError).toBe('Could not load this week.');
  expect(result.current.weekly.loading).toBe(false);
  const retry = pendingRead();
  act(() => result.current.weekly.refresh());
  expect(result.current.weekly.loading).toBe(true);
  expect(result.current.weekly.loadError).toBeNull();
  await act(async () => retry.reject(new Error('Still unavailable.')));
  const next = pendingRead();
  act(() => result.current.navigate(path(3)));
  expect(renders.filter(render => render.weekId === 'slot:M1:3')
    .every(render => render.loading && !render.error && !render.selected)).toBe(true);
  await act(async () => next.resolve(response(3)));
  expect(result.current.weekly.real?.selectedWeek?.weekId).toBe('slot:M1:3');
  expect(result.current.weekly.loadError).toBeNull();
});
