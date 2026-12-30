import { describe, expect, it } from 'vitest';
import { assessmentFindings, reportEvidence, reportExplanation } from './reportPresentation';

describe('Manager report source presentation', () => {
  it('presents saved sentences without changing findings, qualifiers or numbers', () => {
    expect(assessmentFindings('The saved score is 3.5. Evidence does not confirm every requirement.')).toEqual([
      'The saved score is 3.5.', 'Evidence does not confirm every requirement.',
    ]);
    expect(assessmentFindings('')).toEqual([]);
  });
  it.each([
    ['2026-12-09T09:59:08.833000+00:00 to 2026-12-09T10:56:56.634000+00:00', '9 Dec 2026, 09:59:08 – 10:56:56'],
    ['2026-07-09T09:00:00Z to 2026-07-09T10:00:00Z', '9 Jul 2026, 10:00:00 – 11:00:00'],
    ['2026-07-09T22:30:00Z to 2026-07-09T23:30:00Z', '9 Jul 2026, 23:30:00 – 10 Jul 2026, 00:30:00'],
  ])('formats verified instants in UK time: %s', (text, expected) => {
    const source = { id: 'actual', sessionId: 'example', sourceReference: 'attendance:example', text };
    expect(reportEvidence(source)).toEqual({ label: 'Recorded session time', text: expected, meta: 'UK time · Verified attendance record' });
    expect(source.text).toBe(text);
  });
  it.each([
    '2026-07-09T09:00:00 to 2026-07-09T10:00:00',
    '2026-07-09T10:00:00Z to 2026-07-09T09:00:00Z',
    'Not supplied',
  ])('preserves unverified time text without inventing a time zone: %s', text => {
    expect(reportEvidence({ id: 'actual', sessionId: 'example', sourceReference: 'attendance:example', text }).text).toBe(text);
  });
  it('keeps scheduled calendar dates separate from transcript evidence', () => {
    const source = { id: 'planned', sessionId: 'example', sourceReference: 'booking:example', text: '2026-12-10' };
    expect(reportEvidence(source)).toEqual({ label: 'Planned review date', text: '10 Dec 2026', meta: 'Scheduled date · UK' });
    expect(reportEvidence({ ...source, text: '2026-02-31' }).text).toBe('2026-02-31');
    expect(reportEvidence({ ...source, sourceReference: 'transcript:example' }).text).toBe(source.text);
  });
  it('keeps quote text and the actual speaker while simplifying timestamp precision', () => {
    const source = { id: 'cue', sessionId: 'example', sourceReference: 'transcript:example',
      text: 'An unchanged example quote.', speaker: 'Example coach', timestamp: '00:05:14.997' };
    expect(reportEvidence(source)).toEqual({ label: 'Transcript excerpt', text: source.text, meta: 'Example coach · At 00:05:14' });
    expect(source.timestamp).toBe('00:05:14.997');
  });
  it('labels duration rounding and preserves other assessment explanations', () => {
    expect(reportExplanation('Verified actual duration: 57.7967 minutes.')).toBe('Verified duration: 57 min 48 sec (rounded to the nearest second).');
    expect(reportExplanation('Verified actual duration: 59.9999 minutes.')).toBe('Verified duration: 60 min 0 sec (rounded to the nearest second).');
    expect(reportExplanation('The planned date is unavailable.')).toBe('The planned date is unavailable.');
  });
});
