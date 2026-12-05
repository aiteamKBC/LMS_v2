import { beforeEach, expect, it, vi } from 'vitest';
import { fetchAssignedLearnerProgress, type AssignedLearnerProgress } from '@/api/assignedLearners';
import { createProgressLoader } from '../assignedLearnerProgressLoader';

vi.mock('@/api/assignedLearners', () => ({ fetchAssignedLearnerProgress: vi.fn() }));
const row: AssignedLearnerProgress = { available: { completed: 1, total: 2, percent: 50 }, due: null, undatedActivities: 1, asOfDate: '2026-12-05', timeZone: 'Europe/London' };
const target = { scope: 'programme' as const, id: 'P', name: 'Programme' };
const flush = async () => { await Promise.resolve(); await Promise.resolve(); };
beforeEach(() => { vi.mocked(fetchAssignedLearnerProgress).mockReset(); });

it('shows a fast learner without waiting for slower learners and bounds concurrency', async () => {
  const finish = new Map<string, (rows: Record<string, AssignedLearnerProgress>) => void>();
  vi.mocked(fetchAssignedLearnerProgress).mockImplementation((_target, [id]) => new Promise(resolve => finish.set(id, resolve)));
  const loader = createProgressLoader(target);
  loader.start(); loader.want(['1', '2', '3', '4', '5']);
  expect([...finish.keys()]).toEqual(['1', '2', '3']);
  finish.get('2')!({ '2': row }); await flush();
  expect(loader.get('2')).toEqual(row);
  expect(loader.get('1')).toBeUndefined();
  expect([...finish.keys()]).toEqual(['1', '2', '3', '4']);
  loader.want(['2', '5']);
  finish.get('3')!({ '3': row }); await flush();
  expect([...finish.keys()]).toEqual(['1', '2', '3', '4', '5']);
  expect(fetchAssignedLearnerProgress).toHaveBeenCalledTimes(5);
  loader.stop();
  finish.get('1')!({ '1': row }); await flush();
  expect(loader.get('1')).toBeUndefined();
});

it('pauses queued work on transport failure and resumes only on retry', async () => {
  vi.mocked(fetchAssignedLearnerProgress).mockRejectedValue(new Error('Unavailable'));
  const loader = createProgressLoader(target);
  loader.start(); loader.want(['1', '2', '3', '4']); await flush();
  expect(fetchAssignedLearnerProgress).toHaveBeenCalledTimes(3);
  loader.want(['4']); await flush();
  expect(loader.hasErrors(['4'])).toBe(true);
  expect(fetchAssignedLearnerProgress).toHaveBeenCalledTimes(3);
  vi.mocked(fetchAssignedLearnerProgress).mockResolvedValue({ '4': row });
  loader.retryErrors(); await flush();
  expect(loader.get('4')).toEqual(row);
  loader.stop();
});

it('restarts after StrictMode cleanup without accepting aborted results', async () => {
  let finish!: (rows: Record<string, AssignedLearnerProgress>) => void;
  vi.mocked(fetchAssignedLearnerProgress).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
    .mockResolvedValue({ '1': row });
  const loader = createProgressLoader(target);
  loader.start(); loader.want(['1']); loader.stop(); loader.start();
  finish({ '1': { error: 'Stale' } }); await flush();
  expect(loader.get('1')).toEqual(row);
  expect(fetchAssignedLearnerProgress).toHaveBeenCalledTimes(2);
  loader.stop();
});
