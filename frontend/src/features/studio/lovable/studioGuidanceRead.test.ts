import { afterEach, expect, it, vi } from 'vitest';
import { readStudioGuidance } from './studioGuidanceRead';
const read = vi.hoisted(() => vi.fn());
vi.mock('@/api/learnerRead', () => ({ readLearnerJson: read }));
afterEach(() => vi.clearAllMocks());
const payload = { id: '42', moduleId: 'M', weekId: 'W', resourceUrls: [],
  components: [{ componentId: 'G', moduleId: 'M', weekId: 'W', contentHtml: 'Instructions' }] };
it('requests only bounded selected guidance through the shared account-aware reader', async () => {
  read.mockResolvedValue(payload);
  expect(await readStudioGuidance('commercial', '42', 'M', 'W', ['G'])).toBe(payload);
  expect(read).toHaveBeenCalledWith('/learner_api/studio/commercial/42/guidance/?moduleId=M&weekId=W&componentId=G', { revalidate: false });
});
it.each([{ id: '99' }, { moduleId: 'OTHER' }, { weekId: 'OTHER' }, { components: [] },
  { components: [{ componentId: 'G', moduleId: 'OTHER', weekId: 'W' }] }, { resourceUrls: null }])('rejects cross-scope or malformed replies: %j', async change => {
  read.mockResolvedValue({ ...payload, ...change });
  await expect(readStudioGuidance('commercial', '42', 'M', 'W', ['G'])).rejects.toThrow('could not be loaded or verified');
});
