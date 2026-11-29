import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useCurriculumModules } from '../useCurriculumModules';
import { fetchCurriculumModules, type CurriculumModule } from '@/lib/curriculumApi';

vi.mock('@/lib/curriculumApi', () => ({ fetchCurriculumModules: vi.fn() }));
vi.mock('@/hooks/useRefreshOnReturn', () => ({ useLiveRefresh: vi.fn() }));

const current = (groupId: string, group: string) => [
  { moduleCatalogueId: 'MOD-ONE', name: 'Scheduling', groupId, group } as CurriculumModule,
];

describe('Module Builder group freshness', () => {
  beforeEach(() => vi.clearAllMocks());

  it('reads the corrected group on entry instead of accepting a stale cached card', async () => {
    vi.mocked(fetchCurriculumModules).mockImplementation(async (_signal, options) => (
      options?.revalidate ? current('GROUP-ONE', 'G1-W') : current('', '')
    ));
    const { result } = renderHook(() => useCurriculumModules({ compact: true, revalidate: true }));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.modules[0]).toMatchObject({ groupId: 'GROUP-ONE', group: 'G1-W' });
  });

  it('adopts the new id and name together after editing, including a cleared group', async () => {
    const fetch = vi.mocked(fetchCurriculumModules);
    fetch.mockResolvedValue(current('GROUP-ONE', 'G1-W'));
    const { result } = renderHook(() => useCurriculumModules({ compact: true, revalidate: true }));
    await waitFor(() => expect(result.current.loading).toBe(false));
    fetch.mockResolvedValue(current('GROUP-TWO', 'G2'));
    await act(() => result.current.reload({ silent: true }));
    expect(result.current.modules[0]).toMatchObject({ groupId: 'GROUP-TWO', group: 'G2' });
    fetch.mockResolvedValue(current('GROUP-TWO', 'Renamed group'));
    await act(() => result.current.reload({ silent: true }));
    expect(result.current.modules[0].group).toBe('Renamed group');
    fetch.mockResolvedValue(current('', ''));
    await act(() => result.current.reload({ silent: true }));
    expect(result.current.modules[0]).toMatchObject({ groupId: '', group: '' });
  });
});
