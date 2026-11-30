import { describe, expect, it } from 'vitest';
import type { LearnerComponentEntry, LearnerComponentProgress, LearnerDetail, LearnerQuizAttempt } from '@/api/learnerDetail';
import { emptyMonthlyAssignment } from '@/api/monthlyAssignment';
import { monthlyActivities, monthlyActivityText } from './monthlyActivities';
import { standardMonthlyPresentation } from './standardMonthlyPresentation';

const at = '2026-11-26T10:00:00Z';
const component = (id: string, codes: string[], extra: Partial<LearnerComponentEntry> = {}): LearnerComponentEntry => ({
  componentId: id, component: id, module: 'Module', week: 'Week 1', expectedOtjh: 1,
  ksbMappings: codes.map(code => ({ code, weight: 1, description: '', classification: '' })), ...extra,
});
const quiz = (extra: Partial<LearnerQuizAttempt> = {}): LearnerQuizAttempt => ({
  componentId: 'quiz', quizId: 7, grade: .8, passed: true, startedAt: at, submittedAt: at, ksbs: [], ...extra,
});
const completed = (id: string, extra: Partial<LearnerComponentProgress> = {}): LearnerComponentProgress => ({
  kind: 'component', componentId: id, componentType: 'reading', startedAt: at, submittedAt: at, timeTaken: '10:00', ksbs: [], ...extra,
});
const detail = (extra: Partial<LearnerDetail> = {}): LearnerDetail => ({
  components: [], quizAttempts: [], videoProgress: [], componentProgress: [], activityFeed: [], ksbs: [], ...extra,
} as unknown as LearnerDetail);

describe('completed monthly activity KSBs', () => {
  it('shows mapped KSBs for passed quizzes, readings, videos and verified attendance', () => {
    const input = detail({
      components: [component('quiz', ['K1', 'S1']), component('reading', ['K2']), component('video', ['S2']), component('session', ['B1'])],
      quizAttempts: [quiz()],
      videoProgress: [{ kind: 'video', componentId: 'video', submittedAt: at, startedAt: at, timeTaken: '10:00' }],
      componentProgress: [completed('reading'), completed('session', { componentType: 'live_session', timeTrackingSource: 'verified_teams_attendance' })],
    });
    expect(monthlyActivities(input, '2026-11').map(row => row.ksbs)).toEqual([['K1', 'S1'], ['S2'], ['K2'], ['B1']]);
    expect(input.quizAttempts[0].ksbs).toEqual([]);
  });

  it('preserves historical saved codes instead of replacing them with current mappings', () => {
    const rows = monthlyActivities(detail({ components: [component('reading', ['K9'])],
      componentProgress: [completed('reading', { ksbs: ['K1', 'S2'] }), completed('removed', { ksbs: ['B1'] })],
    }), '2026-11');
    expect(rows.map(row => row.ksbs)).toEqual([['K1', 'S2'], ['B1']]);
  });

  it('does not borrow codes from another component or ambiguous shared quiz', () => {
    const rows = monthlyActivities(detail({ components: [
      component('one', ['K1'], { quizMeta: { quizId: 7, questions: 10, duration: 10, timeUnit: 'minutes' } }),
      component('two', ['K2'], { quizMeta: { quizId: 7, questions: 10, duration: 10, timeUnit: 'minutes' } }),
    ], quizAttempts: [quiz({ componentId: 'removed' }), quiz({ componentId: null })],
    componentProgress: [completed('unmapped', { componentTitle: 'one' })] }), '2026-11');
    expect(rows.map(row => row.ksbs)).toEqual([[], [], []]);
  });

  it('resolves a legacy quiz only within its unambiguous module and week', () => {
    const meta = { quizId: 7, questions: 10, duration: 10, timeUnit: 'minutes' };
    expect(monthlyActivities(detail({ components: [
      component('one', ['K1'], { quizMeta: meta, moduleId: 'm1', weekId: 'w1' }),
      component('two', ['K2'], { quizMeta: meta, moduleId: 'm2', weekId: 'w2' }),
    ], quizAttempts: [quiz({ componentId: null, moduleId: 'm2', weekId: 'w2' })] }), '2026-11')[0].ksbs).toEqual(['K2']);
  });

  it('supports retained quiz components without changing attempt history', () => {
    expect(monthlyActivities(detail({ retiredQuizComponents: [component('quiz', ['S1'], { retired: true })], quizAttempts: [quiz()] }), '2026-11')[0].ksbs).toEqual(['S1']);
  });

  it('excludes failed and unpassed quizzes even if their feed says completed', () => {
    const input = detail({ components: [component('quiz', ['K1'])],
      quizAttempts: [quiz({ passed: false }), quiz({ passed: undefined as unknown as boolean, attempt: 2 })],
      activityFeed: [{ kind: 'quiz', componentId: 'quiz', quizId: 7, at, title: 'Quiz', action: 'Completed', passed: true }],
      componentProgress: [completed('failed', { passed: false, ksbs: ['S1'] })],
    });
    expect(monthlyActivities(input, '2026-11')).toEqual([]);
  });

  it('does not award mappings for incomplete attendance or quiz reading alone', () => {
    const rows = monthlyActivities(detail({ components: [component('session', ['B1']), component('quiz', ['K1'])],
      componentProgress: [completed('session', { completionEligible: false }), completed('quiz', { kind: 'quiz_reading' })],
    }), '2026-11');
    expect(rows.map(row => row.ksbs)).toEqual([[], []]);
  });

  it('does not treat a feed-only quiz reading as a passed quiz', () => {
    const input = detail({ components: [component('quiz', ['K1'], { quizMeta: { quizId: 7, questions: 10, duration: 10, timeUnit: 'minutes' } })],
      activityFeed: [{ kind: 'component', quizId: 7, at, title: 'Quiz reading', action: 'Completed reading' }],
    });
    expect(monthlyActivities(input, '2026-11')[0].ksbs).toEqual([]);
  });

  it('requires tutor acceptance before filling missing mapped codes', () => {
    const input = detail({ components: [component('reading', ['K1'], { tutorValidationRequired: true })], componentProgress: [completed('reading')] });
    expect(monthlyActivities(input, '2026-11')[0].ksbs).toEqual([]);
    input.componentMarkingStatus = { reading: { status: 'accepted', feedback: '', reviewedAt: null, reviewedBy: '' } };
    expect(monthlyActivities(input, '2026-11')[0].ksbs).toEqual(['K1']);
  });

  it('fills feed-only completions and does not duplicate matched progress', () => {
    const input = detail({ components: [component('reading', [' K1 ', 'K1', ''])],
      componentProgress: [completed('reading')],
      activityFeed: [{ kind: 'component', componentId: 'reading', at, title: 'Reading', action: 'Completed' },
        { kind: 'component', componentId: 'reading', at: '2026-11-27T10:00:00Z', title: 'Older completion', action: 'Completed' }],
    });
    expect(monthlyActivities(input, '2026-11').map(row => row.ksbs)).toEqual([['K1'], ['K1']]);
  });

  it('keeps the selected business month and learner isolated', () => {
    const input = detail({ components: [component('reading', ['K1'])],
      componentProgress: [completed('reading', { submittedAt: '2026-08-31T23:30:00Z' })],
    });
    expect(monthlyActivities(input, '2026-08')).toEqual([]);
    expect(monthlyActivities(input, '2026-09')[0]).toMatchObject({ date: '2026-09-01', ksbs: ['K1'] });
    expect(monthlyActivities(detail(), '2026-09')).toEqual([]);
    expect(monthlyActivities(null, '2026-09')).toEqual([]);
  });

  it('keeps presentation notes consistent with the reflection table', () => {
    const input = detail({ components: [component('quiz', ['K1', 'S1'])], quizAttempts: [quiz()] });
    expect(monthlyActivityText(monthlyActivities(input, '2026-11')[0])).toContain('KSBs: K1, S1');
    const slides = standardMonthlyPresentation('Assignment', '', '', '', emptyMonthlyAssignment([], '2026-11'), input, '');
    expect(slides.find(slide => slide.title === 'Additional learning')?.notes).toContain('KSBs: K1, S1');
  });
});

const progress = (value: object) => ({ kind: 'component' as const, componentType: 'reading', componentId: 'reading', componentTitle: 'Completed reading', submittedAt: '2026-10-12T10:00:00Z', startedAt: null, timeTaken: null, feedback: 'Full reading reflection', ksbs: ['K1'], ...value });

it('uses completed records even without feed metadata, retaining time, KSBs and reflection', () => {
  const source = detail({ activityFeed: [], componentProgress: [progress({ reportedTime: '30 minutes', timeTrackingSource: 'timer' })] });
  const before = JSON.stringify(source);
  expect(monthlyActivities(source, '2026-10')).toEqual([{ title: 'Completed reading', date: '2026-10-12', result: 'Completed', reflection: 'Full reading reflection', ksbs: ['K1'], time: '30 minutes', source: 'timer' }]);
  expect(JSON.stringify(source)).toBe(before);
  expect(monthlyActivities(source, '2026-09')).toEqual([]);
  expect(monthlyActivities(detail({}), '2026-10')).toEqual([]);
});

it('matches equivalent timestamps without duplicating feed rows or mixing two component placements', () => {
  const source = detail({ componentProgress: [progress({}), progress({ componentId: 'second', feedback: 'Second reflection' })], activityFeed: [
    { kind: 'component', componentId: 'reading', title: 'Reading title', action: 'Completed reading', at: '2026-10-12T11:00:00+01:00' },
    { kind: 'component', componentId: 'second', title: 'Second title', action: 'Completed', at: '2026-10-12T10:00:00.000Z' },
  ] });
  expect(monthlyActivities(source, '2026-10').map(a => [a.title, a.reflection])).toEqual([['Reading title', 'Full reading reflection'], ['Second title', 'Second reflection']]);
});

it('excludes unfinished records, failed attempts and other months; uses the UK month boundary', () => {
  const source = detail({ componentProgress: [progress({ submittedAt: '' }), progress({ passed: false }),
    progress({ submittedAt: '2026-09-30T23:30:00Z', componentId: 'boundary' }), progress({ submittedAt: '2026-09-29T10:00:00Z' })],
    quizAttempts: [{ quizId: 1, passed: false, grade: 0.2, startedAt: '', submittedAt: '2026-10-12T10:00:00Z' }],
    activityFeed: [{ kind: 'quiz', quizId: 1, passed: false, title: 'Failed quiz', action: 'Completed quiz', at: '2026-10-12T10:00:00Z' }],
  });
  expect(monthlyActivities(source, '2026-10')).toHaveLength(1);
  expect(monthlyActivities(source, '2026-10')[0].date).toBe('2026-10-01');
});

it('retains a passed quiz without feed entries and never uses a different quiz placement for its feedback', () => {
  const source = detail({ quizAttempts: [
    { quizId: 1, componentId: 'first', componentTitle: 'First quiz', passed: true, grade: 1, startedAt: '', submittedAt: '2026-10-12', feedback: 'First feedback' },
    { quizId: 1, componentId: 'second', componentTitle: 'Second quiz', passed: true, grade: 1, startedAt: '', submittedAt: '2026-10-12', feedback: 'Second feedback' },
  ] });
  expect(monthlyActivities(source, '2026-10').map(a => a.reflection)).toEqual(['First feedback', 'Second feedback']);
});

it('links quiz-reading feed entries to their synthetic progress IDs without duplicate activities', () => {
  const source = detail({ componentProgress: [
    progress({ kind: 'quiz_reading', componentId: 'quiz-reading:12:1', feedback: 'Reading attempt one', submittedAt: '2026-10-12T10:00:00Z' }),
    progress({ kind: 'quiz_reading', componentId: 'quiz-reading:12:2', feedback: 'Reading attempt two', submittedAt: '2026-10-13T10:00:00Z' }),
  ], activityFeed: [
    { kind: 'component', quizId: 12, title: 'Quiz preparation one', action: 'Completed reading', at: '2026-10-12T11:00:00+01:00' },
    { kind: 'component', quizId: 12, title: 'Quiz preparation two', action: 'Completed reading', at: '2026-10-13T10:00:00Z' },
  ] });
  expect(monthlyActivities(source, '2026-10').map(a => [a.title, a.reflection])).toEqual([
    ['Quiz preparation two', 'Reading attempt two'], ['Quiz preparation one', 'Reading attempt one'],
  ]);
});
