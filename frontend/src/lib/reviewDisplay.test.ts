import { describe, expect, it } from 'vitest';
import { reviewDisplayTitle, reviewDisplayTopic } from './reviewDisplay';

describe('public review names', () => {
  it.each([
    ['mcm', 'Monthly Coaching Meeting'], ['aptem_mcm', 'Monthly Coaching Meeting'],
    ['progress_review', 'Progress Review'], ['aptem_progress_review', 'Progress Review'],
  ])('uses %s classification instead of the internal template name', (reviewTypeCode, label) => {
    const review = { template: { name: 'Phase B.5 validation MCM', reviewTypeCode }, instance: { occurrenceNumber: null } };
    expect(reviewDisplayTitle(review)).toBe(label);
    expect(reviewDisplayTopic(review)).toBeNull();
    expect(review.template.name).toBe('Phase B.5 validation MCM');
  });

  it('keeps Skills Radar distinct for both source rows and party forms', () => {
    expect(reviewDisplayTitle({ importedReviewType: 'Progress Review (+ Skills Radar)', title: 'Global PR' }))
      .toBe('Progress Review + Skills Radar');
    expect(reviewDisplayTitle({ template: { name: 'Global PR', reviewTypeCode: 'aptem_progress_review', reviewFamily: 'PR_SKILLS_RADAR' } }))
      .toBe('Progress Review + Skills Radar');
  });

  it.each([undefined, null, 0, -1, Number.NaN])('omits an absent or invalid occurrence (%s)', occurrenceNumber => {
    expect(reviewDisplayTitle({ reviewTypeCode: 'mcm', occurrenceNumber })).toBe('Monthly Coaching Meeting');
  });

  it('uses an explicit occurrence or supplied sequence without parsing numbers from names', () => {
    expect(reviewDisplayTitle({ reviewTypeCode: 'mcm', occurrenceNumber: 2, sequence: 9 })).toBe('Monthly Coaching Meeting #2');
    expect(reviewDisplayTitle({ source: 'mcr', sequence: 3 })).toBe('Monthly Coaching Meeting #3');
    expect(reviewDisplayTitle({ type: 'Progress Review', name: 'Progress Review 10' })).toBe('Progress Review');
  });

  it.each(['Global MCM', 'Global PR', 'MCM Custom Template', 'MCM programme override', 'Phase A validation PR', 'C5 TEST PR REVIEW', 'review test', 'Progress Review 2 - New'])('does not expose internal/redundant topic %s', name => {
    expect(reviewDisplayTopic({ type: 'Progress Review', name })).toBeNull();
  });

  it.each(['RM 1: Risk Management Fundamentals - Monthly Coaching Review', 'Data validation', 'Test Driven Development'])('preserves the genuine topic %s as secondary text', name => {
    const review = { type: 'Monthly Coaching Meeting', name };
    expect(reviewDisplayTitle(review)).toBe('Monthly Coaching Meeting');
    expect(reviewDisplayTopic(review)).toBe(name);
  });

  it('keeps a source topic separate from the internal form and programme names', () => {
    const review = { programme: 'Project Management', template: { name: 'Phase B.5 validation MCM', reviewFamily: 'MCM', topic: 'Risk Management' } };
    expect(reviewDisplayTitle(review)).toBe('Monthly Coaching Meeting');
    expect(reviewDisplayTopic(review)).toBe('Risk Management');
    expect(reviewDisplayTopic({ source: 'mcr', programme: 'Project Management', title: 'Project Management MCM' })).toBeNull();
  });

  it('leaves unrelated review types and live sessions named as configured', () => {
    expect(reviewDisplayTitle({ template: { name: 'Personal Support Plan', reviewTypeCode: 'aptem_psp' } })).toBe('Personal Support Plan');
    expect(reviewDisplayTitle({ title: 'Lab induction', source: 'live-session' })).toBe('Lab induction');
    expect(reviewDisplayTitle({ title: 'Exit Interview', reviewTypeCode: 'custom', source: 'progress-review' })).toBe('Exit Interview');
    expect(reviewDisplayTitle({ title: 'Gateway Review', reviewTypeCode: 'gateway_review', sequence: 1 })).toBe('Gateway Review');
  });
});
