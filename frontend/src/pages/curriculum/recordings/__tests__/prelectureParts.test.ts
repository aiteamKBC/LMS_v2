import { expect, it } from 'vitest';
import type { RecordingsLibrary, LibraryRecording } from '@/api/sessionResults';
import { buildCalendarLectures } from '../model';
import { lectureNeedsAttention, lectureStatusSummary } from '../utils';

it('counts teaching parts and explains a reviewed opening without pretending it is ready', () => {
  const common = { seriesId: 'S', occurrenceId: 'O', sessionNumber: 1,
    startsAt: '2026-12-02T10:00:00Z', recordedAt: '2026-12-02T10:01:00Z',
    endsAt: '2026-12-02T12:00:00Z', duplicateCount: 0, hiddenFromLearners: false };
  const main: LibraryRecording = { ...common, id: 'MAIN', state: 'ready', status: 'available' };
  const intro: LibraryRecording = { ...common, id: 'INTRO', state: 'pending', status: 'verificationRequired',
    teachingExclusion: 'before_verified_teaching' };
  const library = { deliveries: [{ moduleId: 'M', title: 'Lesson', programme: 'P', cohort: 'C', group: 'G',
    programmeActive: true, archived: false, recordingCount: 2, attention: [],
    weeks: [{ weekId: 'W', weekNumber: 1, title: 'Week 1', recordings: [intro, main] }] }],
    recordingCount: 2, attentionChecked: true } as RecordingsLibrary;
  const lecture = buildCalendarLectures(library, 'Africa/Cairo').lectures[0];
  expect(lecture.recordings.map(row => row.id)).toEqual(['MAIN']);
  expect(lectureStatusSummary(lecture)).toBe('Recording ready');
  expect(lecture.statusReason).toContain('1 pre-lecture part was excluded after source review');
  expect(intro.state).toBe('pending');
  const unreviewed = { ...intro, teachingExclusion: undefined };
  library.deliveries[0].weeks[0].recordings = [unreviewed, main];
  const held = buildCalendarLectures(library, 'Africa/Cairo').lectures[0];
  expect(held.recordings).toHaveLength(2);
  expect(lectureStatusSummary(held)).toBe('1 of 2 ready');
});

it('retains a cancellation notice without changing the schedule or hiding another failure', () => {
  const notice: LibraryRecording = {
    id: 'notice', seriesId: 'S', occurrenceId: 'O', sessionNumber: 1,
    startsAt: '2026-12-02T10:00:00Z', recordedAt: '2026-12-02T10:01:00Z',
    endsAt: '2026-12-02T10:03:00Z', duplicateCount: 0, hiddenFromLearners: true,
    state: 'pending', status: 'verificationRequired', teachingExclusion: 'cancellation_notice',
  };
  const library = { deliveries: [{ moduleId: 'M', title: 'Lesson', programme: 'P', cohort: 'C', group: 'G',
    programmeActive: true, archived: false, recordingCount: 1, attention: [],
    weeks: [{ weekId: 'W', weekNumber: 1, title: 'Week 1', recordings: [notice] }] }],
    recordingCount: 1, attentionChecked: true } as RecordingsLibrary;
  const lecture = buildCalendarLectures(library).lectures[0];
  expect(lecture.recordings).toEqual([]);
  expect(lecture.statusReason).toContain('cancellation');
  expect(lecture.cancelled).not.toBe(true);
  expect(lectureNeedsAttention(lecture)).toBe(false);
  library.deliveries[0].weeks[0].recordings.push({ ...notice, id: 'other', teachingExclusion: undefined, state: 'failed' });
  const mixed = buildCalendarLectures(library).lectures[0];
  expect(mixed.recordings.map(row => row.id)).toEqual(['other']);
  expect(lectureNeedsAttention(mixed)).toBe(true);
});
