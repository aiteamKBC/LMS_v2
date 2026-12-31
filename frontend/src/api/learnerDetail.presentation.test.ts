import { beforeEach, expect, it, vi } from 'vitest';
const mocks = vi.hoisted(() => ({ read: vi.fn() }));
vi.mock('./learnerRead', () => ({ readLearnerJson: mocks.read, invalidateLearnerReads: vi.fn() }));
vi.mock('./weeklyLearning', () => ({ invalidateWeeklyLearning: vi.fn() }));
import { fetchLearnerDetail, invalidateLearnerDetailCache } from './learnerDetail';

beforeEach(() => {
  invalidateLearnerDetailCache(); mocks.read.mockReset();
  mocks.read.mockResolvedValue({ id: '19', components: [{ componentId: 'P', type: 'powerpoint' }] });
});

it('uses the narrow Studio contract and shares repeat opens without fetching the training plan', async () => {
  const options = { componentId: 'P', studioPresentation: true };
  const first = await fetchLearnerDetail('commercial', '19', options);
  expect(await fetchLearnerDetail('commercial', '19', options)).toBe(first);
  expect(mocks.read).toHaveBeenCalledTimes(1);
  expect(mocks.read).toHaveBeenCalledWith('/learner_api/learner-detail/commercial/19/?content=studio-presentation&component_id=P');
});
it('keeps Tab View and Studio caches separate and preserves the original activity URL', async () => {
  await fetchLearnerDetail('commercial', '19', { componentId: 'P', studioPresentation: true });
  await fetchLearnerDetail('commercial', '19', { componentId: 'P' });
  expect(mocks.read).toHaveBeenCalledTimes(2);
  expect(mocks.read).toHaveBeenLastCalledWith('/learner_api/learner-detail/commercial/19/?content=activity&component_id=P');
});
it('invalidates a presentation after a saved change and rejects mismatched ownership', async () => {
  const options = { componentId: 'P', studioPresentation: true };
  await fetchLearnerDetail('commercial', '19', options);
  invalidateLearnerDetailCache('commercial', '19');
  mocks.read.mockResolvedValue({ id: 'OTHER', components: [{ componentId: 'P' }] });
  await expect(fetchLearnerDetail('commercial', '19', options)).rejects.toThrow('different activity');
});
