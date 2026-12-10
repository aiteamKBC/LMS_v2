import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { resetBulkAttendanceDataCache, useBulkAttendanceData } from './useBulkAttendanceData';
import { fetchBulkAttendanceCohorts, fetchBulkAttendanceLearners } from '@/api/bulkAttendanceLearners';
import { fetchCurriculumOverview, fetchCurriculumSessions } from '@/lib/curriculumApi';
import type { CurriculumOverview } from '@/lib/curriculumApi';

vi.mock('@/api/bulkAttendanceLearners', () => ({
  fetchBulkAttendanceCohorts: vi.fn(), fetchBulkAttendanceLearners: vi.fn(),
}));
vi.mock('@/lib/curriculumApi', () => ({
  fetchCurriculumOverview: vi.fn(), fetchCurriculumSessions: vi.fn(), fetchCurriculumScopeLearnerRoster: vi.fn(),
}));

const historical = { id: 'C-old', name: 'February 2026', programmeId: 'P1', programme: 'Example programme',
  startDate: '2026-02-01', endDate: '', historical: true };
const overview = {
  programmes: [{ id: 'P1', sourceId: 'P1', name: 'Example programme' }, { id: 'P2', name: 'Other programme' }],
  cohorts: [{ ...historical, id: 'C-active', status: 'active', historical: undefined }],
  groups: [{ id: 'G1', name: 'Example group', programmeId: 'P1', cohort: 'February 2026', cohortId: '' }],
  modules: [], sessions: [],
} as unknown as CurriculumOverview;

describe('Bulk attendance historical cohorts', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    resetBulkAttendanceDataCache();
    vi.mocked(fetchCurriculumOverview).mockResolvedValue(overview);
    vi.mocked(fetchCurriculumSessions).mockResolvedValue([]);
    vi.mocked(fetchBulkAttendanceLearners).mockResolvedValue({ learners: [], warnings: [] });
    vi.mocked(fetchBulkAttendanceCohorts).mockResolvedValue([historical]);
  });

  it('adds omitted historical cohorts without changing active group membership', async () => {
    const { result } = renderHook(() => useBulkAttendanceData());
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.cohorts.map((row) => row.id)).toEqual(['C-active', 'C-old']);
    expect(result.current.cohorts[1].historical).toBe(true);
    expect(result.current.groups[0].cohortId).toBe('C-active');
    expect(result.current.error).toBeNull();
  });

  it('keeps the assigned cohort label when a learner has no group or scope filter', async () => {
    vi.mocked(fetchBulkAttendanceLearners).mockResolvedValue({ learners: [{
      id: '101', name: 'Example Learner', email: 'learner@example.invalid',
      programme: 'Example programme', cohort: 'February 2026', group: '', endDate: '',
    }, {
      id: '102', name: 'Other Learner', email: 'other@example.invalid',
      programme: 'Example programme', cohort: 'Legacy intake', group: '', endDate: '',
    }], warnings: [] });
    const { result } = renderHook(() => useBulkAttendanceData());
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.learners[0]).toMatchObject({ cohort: 'February 2026', cohortId: 'C-active' });
    expect(result.current.learners[1]).toMatchObject({ cohort: 'Legacy intake', cohortId: '' });
  });

  it('keeps equal cohort names in different programmes and deduplicates by ID', async () => {
    vi.mocked(fetchBulkAttendanceCohorts).mockResolvedValue([
      historical, { ...historical, id: 'C-active', historical: false },
      { ...historical, id: 'C-other', programmeId: 'P2', programme: 'Other programme' },
    ]);
    const { result } = renderHook(() => useBulkAttendanceData());
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.cohorts).toHaveLength(3);
    expect(result.current.cohorts.find((row) => row.id === 'C-other')?.programmeId).toBe('P2');
  });

  it('keeps historical cohorts visible when the authoring overview fails', async () => {
    vi.mocked(fetchCurriculumOverview).mockRejectedValue(new Error('offline'));
    const { result } = renderHook(() => useBulkAttendanceData());
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.cohorts[0].id).toBe('C-old');
    expect(result.current.error).toContain('Programme and cohort filters could not be loaded');
  });

  it('reports historical read failures, preserves current choices and retries', async () => {
    vi.mocked(fetchBulkAttendanceCohorts).mockRejectedValueOnce(new Error('offline'));
    const { result } = renderHook(() => useBulkAttendanceData());
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.cohorts.map((row) => row.id)).toEqual(['C-active']);
    await waitFor(() => expect(result.current.error).toContain('Historical cohort filters could not be loaded'));
    act(() => result.current.retry());
    await waitFor(() => expect(result.current.cohorts).toHaveLength(2));
    expect(result.current.error).toBeNull();
  });
});
