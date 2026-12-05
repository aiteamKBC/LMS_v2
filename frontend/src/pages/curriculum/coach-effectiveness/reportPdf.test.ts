import { describe, expect, it } from 'vitest';
import type { CoachEffectivenessReview } from '@/api/coachingQualityReviews';
import { ratingsReport } from './model';
import { buildCoachEffectivenessReportPdf } from './reportPdf';

describe('Coach Effectiveness PDF report', () => {
  it('creates a paginated PDF from the filtered rating report', () => {
    const records: CoachEffectivenessReview[] = [
      { id: 'one', coachEmail: 'coach@example.invalid', coachName: 'Example Coach',
        startsAt: '2026-11-01T10:00:00Z', meetingKey: 'm1', formKey: 'MCM', formTitle: 'Monthly form',
        criteria: Array.from({ length: 35 }, (_, index) => ({ id: `c${index}`, label: `Criterion ${index + 1}`, rating: 'red' as const })) },
      { id: 'two', coachEmail: 'coach@example.invalid', coachName: 'Example Coach',
        startsAt: '2026-11-02T10:00:00Z', meetingKey: 'm2', formKey: 'MCM', formTitle: 'Monthly form',
        criteria: [{ id: 'c0', label: 'Criterion 1', rating: 'green' }] },
    ];
    const report = ratingsReport(records, 'red');
    const doc = buildCoachEffectivenessReportPdf([{ rating: 'Red', report }], {
      coach: 'Example Coach', form: 'Monthly form', criterion: 'All criteria', month: 'Nov 2026', rating: 'Red',
    });
    const output = doc.output();
    expect(output.startsWith('%PDF-')).toBe(true);
    expect(doc.getNumberOfPages()).toBeGreaterThan(1);
    expect(output).toContain('Meeting Quality Review Report');
    expect(output).toContain('Example Coach');
    expect(output).toContain('Month: Nov 2026');
    expect(output).toContain('35 / 36');
  });

  it('keeps Red and Amber in separate sections when no rating card is selected', () => {
    const records: CoachEffectivenessReview[] = [
      { id: 'one', coachEmail: 'coach@example.invalid', coachName: 'Example Coach',
        startsAt: '2026-11-01T10:00:00Z', meetingKey: 'm1', formKey: 'MCM', formTitle: 'Monthly form',
        criteria: [{ id: 'planning', label: 'Planning', rating: 'red' }, { id: 'support', label: 'Support', rating: 'amber' }] },
    ];
    const doc = buildCoachEffectivenessReportPdf([
      { rating: 'Red', report: ratingsReport(records, 'red') },
      { rating: 'Amber', report: ratingsReport(records, 'amber') },
    ], { coach: 'Example Coach', form: 'Monthly form', criterion: 'All criteria', rating: 'Red and Amber separately' });
    const output = doc.output();
    expect(doc.getNumberOfPages()).toBeGreaterThanOrEqual(2);
    expect(output).toContain('Red ratings: 1 of 2 assessed');
    expect(output).toContain('Amber ratings: 1 of 2 assessed');
  });
});
