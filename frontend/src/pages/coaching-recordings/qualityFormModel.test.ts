import { describe, expect, it } from 'vitest';
import type { QualityTemplate } from '@/api/coachingQualityReviews';
import { blankQualityForm, qualityCompletionIssue } from './qualityFormModel';

const template: QualityTemplate = {
  id: 'feedback-form', title: 'Monthly Coaching', ratings: { gold: '', green: '', amber: '', red: '', na: '' },
  sections: [{ id: 'observation', title: 'Observation', screenshots: false, criteria: [
    { id: 'criterion-1', text: 'Observed practice', type: 'rating', required: true },
  ] }],
};

describe('quality review completion', () => {
  it('finds the first missing detail before criteria and sources', () => {
    const form = blankQualityForm(template, '2026-11-30');
    expect(qualityCompletionIssue(template, form)).toMatchObject({ section: 'details', target: 'header:employer' });
    form.header = { employer: 'Employer', programme: 'Programme', activityDate: '2026-11-30', startDate: '2026-11-01', endDate: '2026-12-01' };
    expect(qualityCompletionIssue(template, form)).toMatchObject({ section: 'details', target: 'sources' });
    form.sources = ['recording'];
    expect(qualityCompletionIssue(template, form)).toMatchObject({ section: 'observation', target: 'rating:criterion-1' });
    form.criteria['criterion-1'] = { rating: 'green', evidence: '' };
    expect(qualityCompletionIssue(template, form)).toMatchObject({ section: 'observation', target: 'evidence:criterion-1' });
    form.criteria['criterion-1'].evidence = 'Observed during the session.';
    expect(qualityCompletionIssue(template, form)).toBeNull();
  });

  it('checks only the displayed teaching details', () => {
    const form = blankQualityForm(template, '2026-11-30');
    form.header.programme = 'Programme';
    form.sources = ['transcript'];
    expect(qualityCompletionIssue(template, form, true)).toMatchObject({ target: 'rating:criterion-1' });
  });
});
