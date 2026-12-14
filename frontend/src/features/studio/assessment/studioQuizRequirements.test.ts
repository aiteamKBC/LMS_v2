import { beforeEach, expect, it, vi } from 'vitest';
import { fetchStudioQuizRequirements } from './studioQuizRequirements';

const read = vi.hoisted(() => vi.fn());
vi.mock('@/api/learnerRead', () => ({ readLearnerJson: read }));
const detail = { id: '42', components: [{ componentId: 'C/1', quizMeta: { quizId: 17 } }] };
beforeEach(() => { vi.clearAllMocks(); read.mockResolvedValue(detail); });

it('requests only the exact learner/component/quiz scope through the canonical reader', async () => {
  expect(await fetchStudioQuizRequirements('commercial', '42', 'C/1', '17')).toBe(detail);
  expect(read).toHaveBeenCalledExactlyOnceWith(
    '/learner_api/learner-detail/commercial/42/?content=studio-quiz&component_id=C%2F1&quiz_id=17',
  );
});

it.each([
  { ...detail, id: '43' },
  { ...detail, components: [] },
  { ...detail, components: [...detail.components, ...detail.components] },
  { ...detail, components: [{ componentId: 'OTHER', quizMeta: { quizId: 17 } }] },
  { ...detail, components: [{ componentId: 'C/1', quizMeta: { quizId: 18 } }] },
])('rejects a response for another identity or ambiguous mapping', async wrong => {
  read.mockResolvedValue(wrong);
  await expect(fetchStudioQuizRequirements('commercial', '42', 'C/1', '17')).rejects.toThrow('different quiz requirements');
});

it('preserves failures for the shared retry UI', async () => {
  read.mockRejectedValue(new Error('Access denied'));
  await expect(fetchStudioQuizRequirements('apprenticeship', '42', 'C/1', '17')).rejects.toThrow('Access denied');
  expect(read).toHaveBeenCalledTimes(1);
});
