import { describe, expect, it } from 'vitest';
import { referenceActivity, isReadingRoomAudio, type CanonicalActivity } from './model';
import { tutorConversationMapping } from './tutorConversationMapping';

const canonical: CanonicalActivity = { id: 'C', title: 'Assigned material', type: 'reading', isQuiz: false,
  status: 'not-started', expectedHours: 0.5, actualHours: null, durationMinutes: null,
  quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true };

describe('canonical Studio material classification', () => {
  it.each([['powerpoint', 'slides'], ['reading', 'reading'], ['quiz', 'quiz'], ['podcast', 'podcast'],
    ['audio', 'podcast'], ['video', 'video'], ['reflection', 'reflection'], ['assignment', 'other'], ['new_format', 'other']])(
    'preserves %s without depending on Risk Management metadata', (type, expected) => {
      const input = { ...canonical, type };
      const before = structuredClone(input);
      const result = referenceActivity(input);
      expect(result.type).toBe(expected);
      expect(result.canonical).toBe(input);
      expect(input).toEqual(before);
    });

  it('labels an unavailable quiz without inventing a published quiz ID or enabling it', () => {
    const result = referenceActivity({ ...canonical, type: 'quiz', isQuiz: false, contentAvailable: false });
    expect(result.type).toBe('quiz');
    expect(result.quizId).toBeUndefined();
    expect(result.canonical.contentAvailable).toBe(false);
  });

  it('does not misclassify a reading as narrated audio because of conflicting editorial metadata', () => {
    const result = referenceActivity({ ...canonical, sourceContentType: 'point_narrated' });
    expect(result.type).toBe('reading');
    expect(isReadingRoomAudio(result)).toBe(false);
  });

  it('keeps slides and navigation-only guides outside reading navigation', () => {
    const reading = referenceActivity(canonical);
    const deck = referenceActivity({ ...canonical, id: 'DECK', type: 'powerpoint' });
    const guideCanonical = { ...canonical, id: 'GUIDE', studio: { navigationOnly: true } };
    const guide = referenceActivity(guideCanonical);
    expect(tutorConversationMapping([reading, deck, guide], 'C').readings.map(a => a.id)).toEqual(['C']);
    expect(deck.readingKind).toBe('PowerPoint presentation');
  });
});
