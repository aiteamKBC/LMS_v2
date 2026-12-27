import '@testing-library/jest-dom/vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import { fetchCoachImportedReviews } from '@/api/coachImportedReviews';
import type { ImportedReview } from '@/api/reviewHistory';
import { CoachImportedArchive } from './CoachImportedArchive';

vi.mock('@/api/coachImportedReviews', () => ({ fetchCoachImportedReviews: vi.fn() }));

const review = (id: string, type: string, modernVisibility: ImportedReview['modernVisibility']): ImportedReview => ({
  id, aptemReviewId: `source-${id}`, name: `${type} ${id}`, type,
  reviewerName: 'Synthetic Coach', plannedDate: '2026-11-25', plannedTime: null,
  completedDate: null, status: 'not-scheduled', extractionStatus: 'complete',
  detailsAvailable: true, sections: [], modernVisibility,
});

beforeEach(() => {
  vi.mocked(fetchCoachImportedReviews).mockReset();
  vi.mocked(fetchCoachImportedReviews).mockResolvedValue([{
    id: '42', aptemId: '700', name: 'Synthetic Learner', learnerType: 'commercial',
    mcm: [review('1', 'Monthly Coaching Meeting', 'absent'), review('2', 'Monthly Coaching Meeting', 'current')],
    reviews: [review('3', 'Progress Review', 'absent'), review('4', 'Gateway Review', 'absent'),
      review('5', 'Progress Review', 'unknown')],
  }]);
});

it.each([
  ['mcm', 'Monthly Coaching Meeting 1', 'Monthly Coaching Meeting 2'],
  ['progress-review', 'Progress Review 3', 'Gateway Review 4'],
  ['other', 'Gateway Review 4', 'Progress Review 3'],
] as const)('keeps absent %s source reviews reachable from history', async (family, visible, hidden) => {
  render(<MemoryRouter><CoachImportedArchive family={family} /></MemoryRouter>);
  expect(fetchCoachImportedReviews).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'View reviews removed from current Aptem lists' }));
  expect(await screen.findByText(visible)).toBeInTheDocument();
  expect(screen.queryByText(hidden)).not.toBeInTheDocument();
  expect(fetchCoachImportedReviews).toHaveBeenCalledWith(expect.any(AbortSignal), 'absent');
  expect(screen.getByRole('link', { name: 'View review' })).toHaveAttribute('href', expect.stringContaining('/coach/review-instances/imported-review%3Asource-'));
});
