import { describe, expect, it } from 'vitest';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { dashboardOverviewFixture } from '@/test/dashboardOverviewFixture';
import { buildJourneyTimeline } from './employerJourneyTimelineData';
import { employerModuleGroups } from './employerModuleGroups';
import { modulePerformance } from './employerPerformanceData';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';

const learner = (id: string, kind: EmployerLearnerCard['kind'] = 'apprenticeship'): EmployerLearnerCard => ({
  id, kind, name: `Learner ${id}`, email: `${id}@example.test`, programme: 'Programme', cohort: '',
  programmeStatus: 'Active', onboardingStatus: '', isActive: true, outstandingCount: 0, documentsTotal: 0,
  otjhProgress: { actual: null, planned: null, percent: null },
});

function duplicateModules() {
  const data = dashboardOverviewFixture();
  const first = { ...data.modules[0], title: 'Risk Management', hoursProgress: { actual: 20, planned: 100 },
    hours: { actual: 10, planned: 100 }, assignments: { submitted: 1, total: 10 },
    attendance: { attended: 1, total: 4 }, ksb: { completed: 1, total: 4 } };
  const second = { ...first, id: 'historical:M2', title: ' risk   management ', start: '2026-08-01', end: '2026-12-31',
    hoursProgress: { actual: 30, planned: 100 }, hours: { actual: 40, planned: 100 },
    assignments: { submitted: 2, total: 10 }, attendance: { attended: 2, total: 4 }, ksb: { completed: 3, total: 4 } };
  data.modules = [first, second];
  data.programme = [{ id: first.id, title: first.title, percent: 35 }, { id: second.id, title: second.title, percent: 40 }];
  return data;
}

describe('employer duplicate modules', () => {
  it('excludes named KSBs modules from the journey while retaining ordinary modules and KSBs', () => {
    const data = dashboardOverviewFixture();
    const regular = data.programme[0];
    data.programme.push({ ...regular, id: 'hidden', title: 'Marketing Manager Level 6-KSBs', percent: 2.25 });
    data.programme.push({ ...regular, id: 'ksbs', title: 'KSBs', percent: 50 });
    const people = [learner('one')];
    const records: EmployerLearningRecords = { 'apprenticeship:one': { status: 'ready', data } };
    const model = buildJourneyTimeline(people, people, records);
    expect(model.modules.map(module => module.title)).toEqual(expect.arrayContaining([regular.title, 'KSBs']));
    expect(model.modules.map(module => module.title)).not.toContain('Marketing Manager Level 6-KSBs');
    expect(model.rows[0].entries.map(entry => entry.percent)).not.toContain(2.25);
  });

  it('keeps catalogue counts when overview metadata also describes cross-module duplicates', () => {
    const data = duplicateModules();
    data.modules.forEach(module => {
      module.activities = { completed: 7, total: 67 };
      module.activityProgress = { completed: 7, total: 67, percent: 10.45 };
      module.duplicates = [{ key: 'shared-component', completed: true, date: '2026-09-01' }];
    });
    const before = structuredClone(data);
    const group = employerModuleGroups(data)[0];
    expect(group.facts.map(module => module.activities)).toEqual([
      { completed: 7, total: 67 }, { completed: 7, total: 67 },
    ]);
    expect(data).toEqual(before);
    // Older and learner projections still need the original duplicate cleanup.
    data.modules.forEach(module => { delete module.activityProgress; });
    expect(employerModuleGroups(data)[0].facts.map(module => module.activities.total).sort((a, b) => a - b)).toEqual([66, 67]);
  });

  it('adds distinct copies once, keeps different full names separate, and preserves the source payload', () => {
    const data = duplicateModules();
    data.programme.push(data.programme[0], { ...data.programme[0], id: 'july', title: 'Risk Management - July', percent: 5 });
    const original = structuredClone(data);
    const groups = employerModuleGroups(data);
    expect(groups.map(group => [group.title, group.percent])).toEqual([['Risk Management', 75], ['Risk Management - July', 5]]);
    expect(groups[0]).toMatchObject({ start: '2026-08-01', end: '2026-12-31' });
    expect(data).toEqual(original);
  });

  it('caps combined progress, preserves unavailable values and separates unnamed modules', () => {
    const data = duplicateModules();
    data.programme[0].percent = 80;
    expect(employerModuleGroups(data)[0].percent).toBe(100);
    data.programme[0].percent = null;
    expect(employerModuleGroups(data)[0].percent).toBe(40);
    data.programme[1].percent = null;
    expect(employerModuleGroups(data)[0].percent).toBeNull();
    data.programme[1].percent = 0;
    expect(employerModuleGroups(data)[0].percent).toBe(0);
    data.programme.forEach(module => { module.title = ''; });
    expect(employerModuleGroups(data)).toHaveLength(2);
  });

  it('combines activity progress on the road, keeps hours separate and averages each learner once in the chart', () => {
    const learners = [learner('one'), learner('two', 'commercial')];
    const first = duplicateModules(), second = duplicateModules();
    second.modules = [{ ...second.modules[0], id: 'different-id', hoursProgress: { actual: 10, planned: 100 } }];
    second.programme = [{ ...second.programme[0], id: 'different-id', percent: 10 }];
    const records: EmployerLearningRecords = {
      'apprenticeship:one': { status: 'ready', data: first },
      'commercial:two': { status: 'ready', data: second },
    };
    const model = buildJourneyTimeline(learners, learners, records);
    expect(model.modules).toHaveLength(1);
    expect(model.modules[0].entries.map(entry => entry.percent)).toEqual([75, 10]);
    expect(model.modules[0].entries.map(entry => entry.hoursPercent)).toEqual([25, 10]);
    expect(model.rows[0].pins).toHaveLength(1);
    expect(model.rows[0].parallelPins).toHaveLength(0);
    expect(model.rows[0].entries[0].facts).toMatchObject({ hoursProgress: { actual: 50, planned: 200 } });
    const result = modulePerformance(learners, records, 'historical:M2');
    expect(result.rows[0].values).toEqual([50, 100, 30, 75]);
    expect(result.measures.map(measure => measure.value)).toEqual([30, 62.5, 20, 50]);
    expect(result.measures.every(measure => measure.available === 2)).toBe(true);
  });

  it('requires complete hours evidence on the journey while retaining available performance indicators', () => {
    const data = duplicateModules();
    data.modules[0].hoursProgress = null;
    data.modules[0].hours.actual = null;
    const people = [learner('one')];
    const records: EmployerLearningRecords = { 'apprenticeship:one': { status: 'ready', data } };
    expect(buildJourneyTimeline(people, people, records).rows[0].entries[0]).toMatchObject({ percent: 75, hoursPercent: null });
    expect(modulePerformance(people, records, 'current:M1').measures[0].value).toBe(40);
    data.modules[1].hoursProgress = null;
    data.modules[1].hours.actual = null;
    expect(buildJourneyTimeline(people, people, records).rows[0].entries[0]).toMatchObject({ percent: 75, hoursPercent: null });
    expect(modulePerformance(people, records, 'current:M1').measures[0].value).toBeNull();
  });

  it.each([0, null, 100])('keeps activity progress %s independent of known hours', activityPercent => {
    const data = dashboardOverviewFixture();
    data.programme[0].percent = activityPercent;
    data.modules[0].hoursProgress = { actual: 6, planned: 10 };
    const people = [learner('one')];
    const records: EmployerLearningRecords = { 'apprenticeship:one': { status: 'ready', data } };
    const model = buildJourneyTimeline(people, people, records);
    expect(model.rows[0].entries[0]).toMatchObject({ percent: activityPercent, hoursPercent: 60 });
    expect(model.rows[0].pins[0]).toMatchObject({ percent: activityPercent, label: 'In progress' });
  });

  it('keeps known hours when the same module has an empty title-only placeholder', () => {
    const data = dashboardOverviewFixture();
    data.modules[0].hoursProgress = { actual: 12, planned: 10 };
    const placeholder = { ...data.modules[0], id: 'unlinked:Module', activities: { completed: 0, total: 0 },
      hoursProgress: { actual: null, planned: null } };
    data.modules.push(placeholder);
    data.programme.push({ id: placeholder.id, title: placeholder.title, percent: null });
    const people = [learner('one')];
    const records: EmployerLearningRecords = { 'apprenticeship:one': { status: 'ready', data } };
    expect(buildJourneyTimeline(people, people, records).rows[0].entries[0].facts?.hoursProgress)
      .toEqual({ actual: 12, planned: 10 });
    expect(buildJourneyTimeline(people, people, records).rows[0].pins).toEqual([]);
    placeholder.activities.total = 1;
    expect(buildJourneyTimeline(people, people, records).rows[0].entries[0].facts?.hoursProgress)
      .toEqual({ actual: null, planned: null });
  });
});
