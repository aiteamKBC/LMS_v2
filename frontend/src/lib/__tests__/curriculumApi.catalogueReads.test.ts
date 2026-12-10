import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  clearCurriculumGetCache, fetchCurriculumDeliveryScope,
  updateCurriculumGroup, updateCurriculumProgramme,
  fetchCurriculumProgrammeDetailModules,
} from '@/lib/curriculumApi';

describe('lightweight curriculum reads', () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    clearCurriculumGetCache();
    fetchMock.mockReset().mockImplementation(async () => new Response(JSON.stringify({ results: [], cohorts: [], groups: [] }), {
      status: 200, headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => {
    clearCurriculumGetCache();
    vi.unstubAllGlobals();
  });

  it.each(['group', 'programme'])('invalidates delivery scope after a %s update', async entity => {
    await fetchCurriculumDeliveryScope();
    await fetchCurriculumDeliveryScope();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    if (entity === 'group') await updateCurriculumGroup('G1', { name: 'Updated' });
    else await updateCurriculumProgramme('P1', { name: 'Updated' });
    await fetchCurriculumDeliveryScope();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).includes('/delivery-scope/'))).toHaveLength(2);
  });

  it('separates the programme workspace projection from full detail and invalidates both after a save', async () => {
    await fetchCurriculumProgrammeDetailModules('P/1', undefined, { visibility: 'all', view: 'workspace' });
    await fetchCurriculumProgrammeDetailModules('P/1', undefined, { visibility: 'all' });
    await fetchCurriculumProgrammeDetailModules('P/1', undefined, { visibility: 'all', view: 'workspace' });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[0][0])).toContain('/P%2F1/detail/modules/?visibility=all&view=workspace');
    expect(String(fetchMock.mock.calls[1][0])).toContain('/P%2F1/detail/modules/?visibility=all');
    await updateCurriculumProgramme('P/1', { name: 'Updated' });
    await fetchCurriculumProgrammeDetailModules('P/1', undefined, { visibility: 'all', view: 'workspace' });
    await fetchCurriculumProgrammeDetailModules('P/1', undefined, { visibility: 'all' });
    expect(fetchMock).toHaveBeenCalledTimes(5);
  });
});
