import { describe, expect, it } from 'vitest';
import type { CoachEffectivenessReview } from '@/api/coachingQualityReviews';
import { coachEffectiveness, coachSummaryRows, improvementTrend, ratingsByMonth, ratingsReport } from './model';

function review(id: string, coachEmail: string, meetingKey: string, startsAt: string,
  ratings: Record<string, 'red' | 'amber' | 'green' | 'gold'>, formKey = 'FORM_MCM'): CoachEffectivenessReview {
  return { id, coachEmail, coachName: coachEmail.split('@')[0], meetingKey, startsAt,
    formKey, formTitle: formKey, criteria: Object.entries(ratings).map(([key, rating]) => ({ id: key, label: key, rating })) };
}

describe('coach effectiveness trends', () => {
  it('tracks improvement, resolution, recurrence and worsening of the same criterion across meetings', () => {
    const records = [
      review('first', 'one@test.invalid', 'm1', '2026-01-01T10:00:00Z', { planning: 'red', support: 'amber' }),
      review('second', 'one@test.invalid', 'm2', '2026-02-01T10:00:00Z', { planning: 'amber', support: 'red' }),
      review('third', 'one@test.invalid', 'm3', '2026-03-01T10:00:00Z', { planning: 'green', support: 'red' }),
      review('other-form', 'one@test.invalid', 'm3', '2026-03-01T10:00:00Z', { planning: 'red' }, 'FORM_PR'),
    ];
    const result = coachEffectiveness(records);

    expect(result.meetings).toHaveLength(3);
    expect(result.improving).toBe(1);
    expect(result.resolved).toBe(1);
    expect(result.worsened).toBe(1);
    expect(result.repeated).toBe(1);
    expect(result.transitionsByOrigin).toEqual({
      red: { resolved: 0, improving: 1, repeated: 1, worsened: 0 },
      amber: { resolved: 1, improving: 0, repeated: 0, worsened: 1 },
    });
    expect(result.recurringCriteria.map((item) => [item.label, item.occurrences, item.rating]))
      .toEqual(expect.arrayContaining([['planning', 1, 'green'], ['support', 2, 'red']]));
    expect(result.recurringCriteria.map((item) => [item.label, item.redOccurrences, item.amberOccurrences]))
      .toEqual(expect.arrayContaining([['planning', 0, 1], ['support', 2, 0]]));
    expect(improvementTrend(result.meetings, 'one@test.invalid')
      .map((point) => [point.month, point.performance, point.declination]))
      .toEqual([['2026-02', 50, 50], ['2026-03', 50, 0]]);
  });

  it('uses one worst rating per criterion in a meeting and keeps coaches separate', () => {
    const records = [
      review('first', 'one@test.invalid', 'm1', '2026-01-01T10:00:00Z', { planning: 'red' }),
      review('same-meeting', 'one@test.invalid', 'm1', '2026-01-01T10:00:00Z', { planning: 'amber' }),
      review('second', 'one@test.invalid', 'm2', '2026-02-01T10:00:00Z', { planning: 'red' }),
      review('other-coach', 'two@test.invalid', 'm3', '2026-02-01T10:00:00Z', { planning: 'amber' }),
    ];
    const one = coachEffectiveness(records, 'one@test.invalid');
    expect(one.meetings).toHaveLength(2);
    expect(one.meetings[0].red).toBe(1);
    expect(one.meetings[0].amber).toBe(0);
    expect(one.repeated).toBe(1);
    expect(one.recurringCriteria[0].occurrences).toBe(1);
    expect(coachEffectiveness(records, 'two@test.invalid').recurringCriteria).toHaveLength(0);
  });

  it('combines all later meetings in each month before calculating the coach improvement rate', () => {
    const records = [
      review('first', 'one@test.invalid', 'm1', '2026-01-01T10:00:00Z', { planning: 'red', support: 'amber' }),
      review('second', 'one@test.invalid', 'm2', '2026-02-01T10:00:00Z', { planning: 'red', support: 'green' }),
      review('third', 'one@test.invalid', 'm3', '2026-02-15T10:00:00Z', { planning: 'amber', support: 'green' }),
      review('fourth', 'one@test.invalid', 'm4', '2026-03-01T10:00:00Z', { planning: 'green' }),
      review('other', 'two@test.invalid', 'm4', '2026-03-02T10:00:00Z', { planning: 'red' }),
    ];
    const meetings = coachEffectiveness(records).meetings;
    const points = improvementTrend(meetings, 'one@test.invalid');
    expect(points.map((point) => [point.month, point.improved, point.declined, point.compared, point.performance, point.declination]))
      .toEqual([['2026-02', 2, 0, 3, 67, 0], ['2026-03', 1, 0, 1, 100, 0]]);
    expect(improvementTrend(meetings, 'one@test.invalid', 'red')
      .map((point) => [point.month, point.performance]))
      .toEqual([['2026-02', 50]]);
    expect(improvementTrend(meetings, 'one@test.invalid', 'amber')
      .map((point) => [point.month, point.performance]))
      .toEqual([['2026-02', 100], ['2026-03', 100]]);
  });

  it('combines all coaches by compared criteria while keeping each coach history separate', () => {
    const records = [
      review('one-first', 'one@test.invalid', 'm1', '2026-01-01T10:00:00Z', { planning: 'red', support: 'amber' }),
      review('two-first', 'two@test.invalid', 'm1', '2026-01-02T10:00:00Z', { planning: 'amber' }),
      review('one-second', 'one@test.invalid', 'm2', '2026-02-01T10:00:00Z', { planning: 'amber', support: 'green' }),
      review('two-second', 'two@test.invalid', 'm2', '2026-02-02T10:00:00Z', { planning: 'red' }),
    ];
    const meetings = coachEffectiveness(records).meetings;
    expect(improvementTrend(meetings, '')).toEqual([
      expect.objectContaining({ month: '2026-02', compared: 3, improved: 2, declined: 1, performance: 67, declination: 33 }),
    ]);
    expect(improvementTrend(meetings, 'two@test.invalid')).toEqual([
      expect.objectContaining({ month: '2026-02', compared: 1, improved: 0, declined: 1, performance: 0, declination: 100 }),
    ]);
  });

  it('builds monthly assessed counts and per-coach rows without duplicating forms or meetings', () => {
    const records = [
      review('first', 'one@test.invalid', 'm1', '2026-01-01T10:00:00Z', { planning: 'red', support: 'amber' }),
      review('duplicate', 'one@test.invalid', 'm1', '2026-01-01T10:00:00Z', { planning: 'amber' }),
      review('second', 'one@test.invalid', 'm2', '2026-02-01T10:00:00Z', { planning: 'red', support: 'green' }),
      review('other', 'two@test.invalid', 'm1', '2026-02-02T10:00:00Z', {}),
      review('empty-month', 'two@test.invalid', 'm2', '2026-03-02T10:00:00Z', {}),
    ];
    const analysis = coachEffectiveness(records);
    expect(ratingsByMonth(analysis.meetings)).toEqual([
      { month: '2026-01', red: 1, amber: 1, green: 0, gold: 0, assessed: 2 },
      { month: '2026-02', red: 1, amber: 0, green: 1, gold: 0, assessed: 2 },
      { month: '2026-03', red: 0, amber: 0, green: 0, gold: 0, assessed: 0 },
    ]);
    expect(coachSummaryRows(analysis.meetings, analysis.recurringCriteria)).toEqual(expect.arrayContaining([
      expect.objectContaining({ email: 'one@test.invalid', meetings: 2, red: 2, amber: 1,
        recurring: 1, compared: 2, improved: 1, declined: 0, improvedPercent: 50, declinedPercent: 0 }),
      expect.objectContaining({ email: 'two@test.invalid', meetings: 2, red: 0, amber: 0,
        recurring: 0, compared: 0, improvedPercent: null, declinedPercent: null }),
    ]));
  });

  it('applies an inclusive UK business-date range while retaining earlier ratings for comparisons', () => {
    const records = [
      review('first', 'one@test.invalid', 'm1', '2026-03-31T20:00:00Z', { planning: 'red' }),
      review('second', 'one@test.invalid', 'm2', '2026-03-31T23:30:00Z', { planning: 'amber' }),
      review('third', 'one@test.invalid', 'm3', '2026-04-02T09:00:00Z', { planning: 'green' }),
    ];
    const analysis = coachEffectiveness(records, '', '', { start: '2026-04-01', end: '2026-04-01' });
    expect(analysis.meetings.map((meeting) => meeting.reviewIds)).toEqual([['second']]);
    expect(analysis.improving).toBe(1);
    expect(analysis.recurringCriteria[0].occurrences).toBe(1);
  });

  it('places a meeting just after midnight UK time in the new month', () => {
    const records = [
      review('first', 'one@test.invalid', 'm1', '2026-03-30T10:00:00Z', { planning: 'red' }),
      review('second', 'one@test.invalid', 'm2', '2026-03-31T20:00:00Z', { planning: 'red' }),
      review('third', 'one@test.invalid', 'm3', '2026-03-31T23:30:00Z', { planning: 'amber' }),
    ];
    expect(improvementTrend(coachEffectiveness(records).meetings, 'one@test.invalid')
      .map((point) => [point.month, point.performance]))
      .toEqual([['2026-03', 0], ['2026-04', 100]]);
  });

  it('limits monthly results while comparing with earlier meetings and ignoring later ratings', () => {
    const records = [
      review('march', 'one@test.invalid', 'm1', '2026-03-30T10:00:00Z', { planning: 'red', support: 'amber' }),
      review('april-first', 'one@test.invalid', 'm2', '2026-03-31T23:30:00Z', { planning: 'amber', support: 'red' }),
      review('april-second', 'one@test.invalid', 'm3', '2026-04-15T10:00:00Z', { planning: 'green', support: 'red' }),
      review('may', 'one@test.invalid', 'm4', '2026-05-01T10:00:00Z', { support: 'green' }),
    ];
    const april = coachEffectiveness(records, '', '2026-04');
    expect(april.meetings.map((meeting) => meeting.key)).toEqual(['one@test.invalid\u0000m2', 'one@test.invalid\u0000m3']);
    expect([april.red, april.amber, april.improving, april.resolved, april.worsened, april.repeated])
      .toEqual([2, 1, 1, 1, 1, 1]);
    expect(april.recurringCriteria.map((item) => [item.label, item.occurrences, item.rating]))
      .toEqual(expect.arrayContaining([['planning', 1, 'green'], ['support', 2, 'red']]));
    expect(improvementTrend(april.meetings, 'one@test.invalid'))
      .toEqual([expect.objectContaining({ month: '2026-04', compared: 4, improved: 2, declined: 1, performance: 50, declination: 25 })]);
  });

  it('reports assessed and flagged criteria by form without counting duplicate reviews twice', () => {
    const records = [
      review('mcm-1', 'one@test.invalid', 'm1', '2026-01-01T10:00:00Z', { planning: 'red', support: 'green' }),
      review('mcm-1-again', 'one@test.invalid', 'm1', '2026-01-01T10:00:00Z', { planning: 'amber' }),
      review('mcm-2', 'one@test.invalid', 'm2', '2026-02-01T10:00:00Z', { planning: 'amber', support: 'green' }),
      review('progress', 'one@test.invalid', 'm2', '2026-02-01T10:00:00Z', { planning: 'red' }, 'FORM_PR'),
    ];
    const report = ratingsReport(records);
    expect([report.meetings, report.assessed, report.flagged]).toEqual([2, 5, 3]);
    expect(report.forms.map((form) => [form.key, form.meetings, form.assessed, form.flagged]))
      .toEqual([['FORM_MCM', 2, 4, 2], ['FORM_PR', 1, 1, 1]]);
    expect(report.forms[0].criteria.find((criterion) => criterion.key === 'planning'))
      .toMatchObject({ assessed: 2, flagged: 2 });
    expect(ratingsReport(records, 'red').flagged).toBe(2);
    expect(ratingsReport(records, 'amber').flagged).toBe(1);
  });
});
