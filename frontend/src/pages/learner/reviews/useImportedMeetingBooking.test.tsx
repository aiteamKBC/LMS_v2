import '@testing-library/jest-dom/vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { fetchReviewHistory, type ImportedReview } from '@/api/reviewHistory';
import { fetchMeetingAttendance } from '@/api/meetingAttendance';
import { useImportedMeetingBooking } from './useImportedMeetingBooking';

vi.mock('@/api/reviewHistory', () => ({ fetchReviewHistory: vi.fn() }));
vi.mock('@/api/meetingAttendance', () => ({ fetchMeetingAttendance: vi.fn() }));

const review = (modernVisibility: ImportedReview['modernVisibility']): ImportedReview => ({
  id: '7', aptemReviewId: 'source-7', name: 'Progress Review', type: 'Progress Review',
  reviewerName: 'Synthetic Coach', plannedDate: '2026-11-25', plannedTime: null,
  completedDate: null, status: 'not-scheduled', extractionStatus: 'complete',
  detailsAvailable: false, sections: [], modernVisibility,
});

beforeEach(() => {
  vi.mocked(fetchReviewHistory).mockReset();
  vi.mocked(fetchMeetingAttendance).mockReset();
  vi.mocked(fetchMeetingAttendance).mockResolvedValue({ sessions: [] } as Awaited<ReturnType<typeof fetchMeetingAttendance>>);
});

it('rejects a direct booking link for a confirmed absent review', async () => {
  vi.mocked(fetchReviewHistory).mockResolvedValue({ learnerId: 42, category: 'progress-review', reviews: [review('absent')] });
  const { result } = renderHook(() => useImportedMeetingBooking({ kind: 'commercial', id: '42' }, '?source=progress-review&reviewId=7'));
  await waitFor(() => expect(result.current.error).toMatch(/no longer available for scheduling/i));
  expect(result.current.target).toBeUndefined();
});

it('keeps an unchecked review available under the existing rule', async () => {
  vi.mocked(fetchReviewHistory).mockResolvedValue({ learnerId: 42, category: 'progress-review', reviews: [review('unknown')] });
  const { result } = renderHook(() => useImportedMeetingBooking({ kind: 'commercial', id: '42' }, '?source=progress-review&reviewId=7'));
  await waitFor(() => expect(result.current.target?.review.id).toBe('7'));
});
