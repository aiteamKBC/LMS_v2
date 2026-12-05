import { describe, expect, it } from 'vitest';
import { lectureFixture, lectureProgressFixture } from '@/test/lectureProgressFixture';
import { lectureCounts } from './lectureCounts';
import { lectureProgress, moduleLectureProgress, programmeLectureProgress } from './lectureProgress';

describe('lecture plan progress', () => {
  it('uses the full plan while the Attendance rate still uses settled outcomes', () => {
    const workspace = lectureProgressFixture();
    expect(programmeLectureProgress(workspace)).toEqual({ attended: 11, total: 16, absent: 2,
      upcoming: 3, inProgress: 0, unmarked: 0, percent: 68.8 });
    expect(lectureCounts(workspace.lectures).rate).toBe(85);
  });

  it('keeps unknown, ongoing and future outcomes separate from absence; late is attended', () => {
    const rows = ['late', 'unmarked', 'in_progress', 'upcoming', 'cancelled'].map((status, i) =>
      lectureFixture(String(i), status as 'late'));
    expect(lectureProgress(rows)).toEqual({ attended: 1, total: 4, absent: 0, upcoming: 1,
      inProgress: 1, unmarked: 1, percent: 25 });
    expect(lectureProgress([]).percent).toBeNull();
    expect(lectureProgress([lectureFixture('future', 'upcoming')]).percent).toBe(0);
  });

  it('counts each lecture identity once but preserves different lectures on the same date', () => {
    const row = lectureFixture('one', 'completed');
    expect(lectureProgress([row, row, lectureFixture('two', 'absent')])).toMatchObject({ attended: 1, total: 2, percent: 50 });
  });

  it('uses live outcomes, not recording completion, and preserves approved recovery rules', () => {
    expect(lectureProgress([
      lectureFixture('recorded', 'completed', { attendanceBasis: 'recorded', liveAttendanceStatus: 'absent' }),
      lectureFixture('recovered', 'absent', { liveAttendanceStatus: 'present', effectiveAttendance: 1 }),
      lectureFixture('excluded', 'completed', { counted: false }),
    ])).toMatchObject({ total: 3, attended: 1, absent: 1, unmarked: 1 });
  });

  it('excludes learning-only modules and uses sums, not averages of module percentages', () => {
    const workspace = lectureProgressFixture();
    workspace.lectures.push(lectureFixture('other', 'absent', { moduleId: 'native:M2', module: 'Other' }),
      lectureFixture('ksb', 'completed', { moduleId: 'native:K', module: 'Professional : KSBs' }));
    workspace.modules.push({ id: 'native:M2', title: 'Other' }, { id: 'native:K', title: 'Professional : KSBs' });
    expect(programmeLectureProgress(workspace)).toMatchObject({ total: 17, attended: 11, percent: 64.7 });
    expect(moduleLectureProgress(workspace, { id: 'current:M1', title: 'Module' })).toMatchObject({ total: 16, percent: 68.8 });
    expect(moduleLectureProgress(workspace, { id: 'current:M2', title: 'Other' })).toMatchObject({ total: 1, percent: 0 });
  });

  it('matches historical Attendance identities without mixing same-name current deliveries', () => {
    const workspace = lectureProgressFixture();
    workspace.modules.push({ id: 'legacy:module', title: 'Module' });
    workspace.lectures.push(lectureFixture('history', 'absent', { moduleId: 'legacy:module', source: 'kbc-attendance' }));
    expect(moduleLectureProgress(workspace, { id: 'legacy:subject-7', title: 'Module' })).toMatchObject({ total: 1, attended: 0 });
    expect(moduleLectureProgress(workspace, { id: 'current:M1', title: 'Module' })).toMatchObject({ total: 16, attended: 11 });
    expect(moduleLectureProgress(workspace, { id: 'current:unknown', title: 'Module' })).toBeNull();
  });

  it('shares the Attendance selector grouping for explicit Dr title variants', () => {
    const workspace = lectureProgressFixture();
    workspace.modules.push({ id: 'legacy:dr. module', title: 'Dr. Module' });
    workspace.lectures.push(lectureFixture('history', 'completed', { moduleId: 'legacy:dr. module', module: 'Dr. Module' }));
    expect(moduleLectureProgress(workspace, { id: 'current:M1', title: 'Module' })).toMatchObject({ total: 17, attended: 12 });
  });

  it('follows the catalogue link of a previous-learning subject even when its title changed', () => {
    const workspace = lectureProgressFixture();
    const module = { id: 'legacy:subject-7', title: 'Previous title', moduleId: 'M1' };
    expect(moduleLectureProgress(workspace, module)).toMatchObject({ total: 16, attended: 11, percent: 68.8 });
  });

  it('excludes classified non-lectures from both numerator and denominator while keeping Attendance intact', () => {
    const workspace = lectureProgressFixture();
    workspace.lectures[0].countsTowardLectureProgress = false;
    workspace.lectures[11].countsTowardLectureProgress = false;
    expect(programmeLectureProgress(workspace)).toEqual({ attended: 10, total: 14, absent: 1,
      upcoming: 3, inProgress: 0, unmarked: 0, percent: 71.4 });
    expect(moduleLectureProgress(workspace, { id: 'current:M1', title: 'Module' })).toMatchObject({ attended: 10, total: 14 });
    expect(lectureCounts(workspace.lectures)).toMatchObject({ all: 16, attended: 11, absent: 2, rate: 85 });
    expect(workspace.lectures).toHaveLength(16);
  });

  it('does not infer exclusions from titles or cap future plans at fourteen', () => {
    const workspace = lectureProgressFixture();
    workspace.lectures[0].title = 'London subject masterclass';
    workspace.lectures[1].title = 'Programme expectations';
    workspace.lectures.push(lectureFixture('new-teaching-session', 'upcoming'));
    expect(programmeLectureProgress(workspace)).toMatchObject({ attended: 11, total: 17 });
  });

  it('uses explicit identity ahead of a same-name historical register', () => {
    const workspace = lectureProgressFixture();
    workspace.modules.push({ id: 'legacy:module', title: 'Module' });
    workspace.lectures.push(lectureFixture('old', 'absent', { moduleId: 'legacy:module', source: 'kbc-attendance' }));
    const module = { id: 'legacy:subject-7', title: 'Module', moduleId: 'M1' };
    expect(moduleLectureProgress(workspace, module)).toMatchObject({ total: 16, attended: 11 });
  });
});
