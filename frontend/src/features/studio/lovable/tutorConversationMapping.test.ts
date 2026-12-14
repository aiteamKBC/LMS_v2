import { describe, expect, it } from 'vitest';
import { referenceActivity } from './model';
import { tutorConversationActivities, tutorConversationMapping } from './tutorConversationMapping';

const activity = (id: string, type = 'reading', links?: string[]) => referenceActivity({ id, title: 'Same title', type,
  isQuiz: false, status: 'not-started', expectedHours: 0, actualHours: 0, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true,
  ...(links ? { sourceReadingComponentIds: links } : {}) });

describe('verified Stakeholder conversations across assigned groups', () => {
  it('uses authorized Point destinations without inventing direct links and retains inaccessible exceptions', () => {
    const reading = activity('READ');
    const audio = activity('ADDITIONAL', 'podcast', []);
    audio.canonical.additionalPointReadingRoomIds = ['READ'];
    const assigned = [reading, audio]; const before = JSON.stringify(assigned);
    const room = tutorConversationActivities(assigned, 'READ', [reading]);
    expect(tutorConversationMapping(room, 'READ')).toMatchObject({ linked: [], additional: [audio], unresolved: [] });
    expect(tutorConversationActivities(assigned, audio.id, [audio])).toEqual(assigned);
    expect(tutorConversationMapping([audio], 'READ').unresolved).toEqual([audio]);
    expect(tutorConversationMapping(assigned, 'OTHER').additional).toEqual([]);
    expect(tutorConversationMapping([audio, { ...reading, canonical: { ...reading.canonical, contentAvailable: false } }], 'READ').unresolved).toEqual([audio]);
    expect(tutorConversationMapping([reading, { ...audio, canonical: { ...audio.canonical, contentAvailable: false } }], 'READ').additional).toEqual([]);
    expect(JSON.stringify(assigned)).toBe(before);
  });
  it('adds only the selected reading’s explicit recordings, keeping Point navigation', () => {
    const r = activity('READ'); const sibling = activity('OTHER');
    const a = activity('AUDIO', 'podcast', ['READ']); const second = activity('SECOND', 'audio', ['READ']);
    const unrelated = activity('UNRELATED', 'podcast', ['OTHER']);
    const weekly = activity('WEEKLY-PODCAST', 'video');
    const assigned = [r, sibling, a, second, unrelated, weekly];
    const before = JSON.stringify(assigned);
    const room = tutorConversationActivities(assigned, 'READ', [r, sibling]);
    expect(room.map(item => item.id)).toEqual(['READ', 'OTHER', 'AUDIO', 'SECOND']);
    expect(tutorConversationMapping(room, 'READ').linked.map(item => item.id)).toEqual(['AUDIO', 'SECOND']);
    expect(JSON.stringify(assigned)).toBe(before);
  });

  it('keeps direct audio and all its verified readings without selecting by order', () => {
    const r = activity('READ'); const r2 = activity('READ2'); const a = activity('AUDIO', 'podcast', ['READ', 'READ2']);
    expect(tutorConversationActivities([r, r2, a], 'AUDIO', [a]).map(item => item.id)).toEqual(['READ', 'READ2', 'AUDIO']);
    expect(tutorConversationActivities([a], 'AUDIO', [a]).map(item => item.id)).toEqual(['AUDIO']);
  });

  it('does not call a verified cross-group recording unmatched, or hide unresolved access', () => {
    const reading = activity('READ'); const linked = activity('AUDIO', 'podcast', ['READ']);
    const unresolved = activity('UNMATCHED', 'podcast', ['ABSENT']);
    const result = tutorConversationMapping([linked, unresolved], '', [reading]);
    expect(result.unresolved.map(item => item.id)).toEqual(['UNMATCHED']);
    expect(tutorConversationActivities([reading, linked], 'NOT-ASSIGNED')).toEqual([]);
  });
});
