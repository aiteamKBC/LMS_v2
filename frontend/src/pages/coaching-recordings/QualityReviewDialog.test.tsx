import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { QualityForm, QualityReview, QualityTemplate } from '@/api/coachingQualityReviews';
import QualityReviewDialog from './QualityReviewDialog';

const api = vi.hoisted(() => ({ qualityReview: vi.fn(), saveQualityReview: vi.fn() }));
vi.mock('@/api/coachingQualityReviews', () => ({ ...api }));
vi.mock('@/pages/learner/monthly-submission/AssignmentPdfPreview', () => ({ AssignmentPdfPreview: () => null }));

const template: QualityTemplate = {
  id: 'feedback-form', title: 'Monthly Coaching', reviewType: 'FORM_MONTHLY_COACHING', version: 1,
  ratings: { gold: 'Gold', green: 'Green', amber: 'Amber', red: 'Red', na: 'N/A' },
  sections: [{ id: 'observation', title: 'Observation', screenshots: false, criteria: [
    { id: 'criterion-1', text: 'Observed practice', type: 'rating', required: true },
  ] }],
};
const completeHeader = { employer: 'Employer', programme: 'Programme', activityDate: '2026-11-30', startDate: '2026-11-01', endDate: '2026-12-01' };

function openReview(form: QualityForm) {
  const review = {
    id: 'review-1', version: 1, reviewType: 'FORM_MONTHLY_COACHING', status: 'draft', form,
    learner: { id: 'learner-1', name: 'Test Learner' }, reviewer: { id: 'reviewer-1', name: 'Test Reviewer', email: 'reviewer@example.invalid' },
    coach: { name: 'Test Coach', email: 'coach@example.invalid' },
    meeting: { eventId: 'event-1', title: 'Monthly Coaching', startsAt: '2026-11-30T12:00:00Z', endsAt: '2026-11-30T13:00:00Z' },
  } as QualityReview;
  api.qualityReview.mockResolvedValue({ review, template, reviewType: review.reviewType });
  render(<MemoryRouter><QualityReviewDialog reviewId={review.id} onClose={() => {}} /></MemoryRouter>);
}

describe('Quality Check completion focus', () => {
  beforeEach(() => { vi.clearAllMocks(); });

  it('opens details and focuses the first missing field without saving', async () => {
    openReview({ header: { ...completeHeader, employer: '' }, criteria: { 'criterion-1': { rating: 'green', evidence: 'Observed.' } }, images: {}, actions: [], sources: ['recording'] });
    fireEvent.click(await screen.findByRole('button', { name: 'Complete review' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Complete Employer');
    await waitFor(() => expect(screen.getByLabelText('Employer')).toHaveFocus());
    expect(api.saveQualityReview).not.toHaveBeenCalled();
  });

  it('opens the first incomplete question and focuses its rating', async () => {
    openReview({ header: completeHeader, criteria: { 'criterion-1': { rating: '', evidence: '' } }, images: {}, actions: [], sources: ['recording'] });
    fireEvent.click(await screen.findByRole('button', { name: 'Complete review' }));
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Gold' })).toHaveFocus());
    expect(api.saveQualityReview).not.toHaveBeenCalled();
  });

  it('focuses the evidence source choices when none is selected', async () => {
    openReview({ header: completeHeader, criteria: { 'criterion-1': { rating: 'green', evidence: 'Observed.' } }, images: {}, actions: [], sources: [] });
    fireEvent.click(await screen.findByRole('button', { name: 'Complete review' }));
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Recording' })).toHaveFocus());
    expect(api.saveQualityReview).not.toHaveBeenCalled();
  });
});
