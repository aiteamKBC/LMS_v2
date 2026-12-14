import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchOverallOtjh } from '../overallOtjh';
import { readLearnerJson } from '../learnerRead';

vi.mock('../learnerRead', () => ({ readLearnerJson: vi.fn() }));
const ready = { status: 'ready', actual_hours: 1.5, known_actual_hours: 1.5,
  programme_actual_hours: 1, historical_free_course_hours: .5, months: [] };
beforeEach(() => vi.clearAllMocks());
describe('overall OTJ contract', () => {
  it('uses the owner route and forces a fresh credentialed learner read', async () => {
    vi.mocked(readLearnerJson).mockResolvedValue(ready);
    expect(await fetchOverallOtjh('commercial', '123')).toEqual(ready);
    expect(readLearnerJson).toHaveBeenCalledWith('/learner_api/overall-otjh/commercial/123/', {
      signal: undefined, ttlMs: 0, revalidate: true,
    });
  });
  it.each([null, {}, { ...ready, actual_hours: null }, { ...ready, actual_hours: '1.5' },
    { ...ready, historical_free_course_hours: -1 }, { ...ready, known_actual_hours: NaN },
    { ...ready, status: 'partial', actual_hours: 1.5 }])('rejects malformed or fabricated completeness', async data => {
    vi.mocked(readLearnerJson).mockResolvedValue(data);
    await expect(fetchOverallOtjh('apprenticeship', '123')).rejects.toThrow();
  });
  it('retains explicit partial and unavailable states', async () => {
    for (const data of [{ ...ready, status: 'partial', actual_hours: null }, { status: 'unavailable', actual_hours: null, months: [] }]) {
      vi.mocked(readLearnerJson).mockResolvedValue(data);
      expect(await fetchOverallOtjh('apprenticeship', '123')).toEqual(data);
    }
  });
});
