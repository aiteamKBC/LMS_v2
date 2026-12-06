import { describe, expect, it } from 'vitest';
import type { OverviewModule } from '@/api/dashboardTabs';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { dashboardOverviewFixture } from '@/test/dashboardOverviewFixture';
import { learnerKey } from './employerDashboardData';
import { employerPerformance, ksbAvailability, modulePerformance } from './employerPerformanceData';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';

const learner = (id: string, kind: EmployerLearnerCard['kind'] = 'apprenticeship'): EmployerLearnerCard => ({
  id, kind, name: `Learner ${id}`, email: `${id}@example.test`, programme: 'Programme', cohort: '',
  programmeStatus: 'Active', onboardingStatus: '', isActive: true, outstandingCount: 0, documentsTotal: 0,
  otjhProgress: { actual: null, planned: null, percent: null },
});

function learning(points: OverviewModule['ksb'][]) {
  const data = dashboardOverviewFixture();
  // All recorded evidence can be accepted while assigned work is unfinished.
  data.metrics.ksb = { completed: 12, total: 12, percent: 100 };
  data.reviews = { completed: 0, total: 0, percent: null };
  data.modules = points.map((ksb, index) => ({ ...data.modules[0], id: `current:M${index}`, ksb }));
  data.programme = data.modules.map(module => ({ id: module.id, title: module.title, percent: 50 }));
  return data;
}

describe('employer KSB performance', () => {
  it('retains incomplete mapping facts without turning mapped points into a full percentage', () => {
    const person = learner('partial');
    const data = learning([{ completed: 2, total: 5 }, null, null]);
    data.modules[1].ksbMapping = { missingActivities: 3, mappedCompleted: 8, mappedTotal: 15 };
    data.modules[2].ksbMapping = { missingActivities: 7, mappedCompleted: 0, mappedTotal: 0 };
    const records: EmployerLearningRecords = { [learnerKey(person)]: { status: 'ready', data } };
    const before = structuredClone(records);
    const result = employerPerformance([person], records, {}, {});
    expect(result.rows[0].ksbAvailability).toMatchObject({ status: 'incomplete', missingActivities: 10,
      knownCompleted: 10, knownTotal: 20, mappedPercent: 50 });
    expect(result.rows[0].ksbAvailability.missing.map(module => module.id)).toEqual(['current:M1', 'current:M2']);
    expect(result.rates[3]).toEqual({ value: null, available: 0 });
    expect(result.performance).toEqual({ value: null, available: 0 });
    expect(result.mappedKsbs).toEqual({ value: 50, available: 1, partialLearners: 1 });
    expect(records).toEqual(before);
  });

  it('displays mapped learner percentages with equal weight while full performance excludes partial results', () => {
    const people = [learner('one'), learner('two', 'commercial'), learner('unknown'), learner('failed')];
    const partial = learning([null]);
    partial.modules[0].ksbMapping = { missingActivities: 2, mappedCompleted: 1, mappedTotal: 2 };
    const zero = learning([null]);
    zero.modules[0].ksbMapping = { missingActivities: 1, mappedCompleted: 0, mappedTotal: 100 };
    const records: EmployerLearningRecords = {
      [learnerKey(people[0])]: { status: 'ready', data: partial },
      [learnerKey(people[1])]: { status: 'ready', data: zero },
      [learnerKey(people[2])]: { status: 'ready', data: learning([null]) },
      [learnerKey(people[3])]: { status: 'error' },
    };
    const result = employerPerformance(people, records, {}, {});
    expect(result.mappedKsbs).toEqual({ value: 25, available: 2, partialLearners: 2 });
    expect(result.rates[3]).toEqual({ value: null, available: 0 });
    expect(result.performance.value).toBeNull();
    expect(result.rows[1].ksbAvailability.mappedPercent).toBe(0);
    expect(result.rows[2].ksbAvailability.mappedPercent).toBeNull();
    expect(result.rows[3].ksbAvailability.mappedPercent).toBeNull();
  });

  it('distinguishes loading, failed reads, no modules, and explicitly empty KSB assignments', () => {
    expect(ksbAvailability(undefined).status).toBe('loading');
    expect(ksbAvailability({ status: 'loading' }).status).toBe('loading');
    expect(ksbAvailability({ status: 'error' }).status).toBe('error');
    expect(ksbAvailability({ status: 'ready', data: learning([]) }).status).toBe('no-modules');
    expect(ksbAvailability({ status: 'ready', data: learning([{ completed: 0, total: 0 }]) }).status).toBe('no-points');
    expect(ksbAvailability({ status: 'ready', data: learning([{ completed: 0, total: 5 }]) }).status).toBe('ready');
  });

  it.each(['apprenticeship', 'commercial'] as const)('uses assigned module points for %s rather than accepted evidence totals', kind => {
    const person = learner('one', kind);
    const records: EmployerLearningRecords = { [learnerKey(person)]: {
      status: 'ready', data: learning([{ completed: 8, total: 15 }]),
    } };
    const original = structuredClone(records);
    const result = employerPerformance([person], records, {}, {});
    expect(result.rows[0].ksb).toBeCloseTo(53.333333);
    expect(result.rates[3]).toEqual({ value: result.rows[0].ksb, available: 1 });
    expect(result.performance).toEqual({ value: result.rows[0].ksb, available: 1 });
    expect(modulePerformance([person], records, '').measures[1]).toMatchObject(result.rates[3]);
    expect(records).toEqual(original);
  });

  it('weights each learner by module point counts, then averages learners equally within the current filters', () => {
    const people = [learner('one'), learner('one', 'commercial'), learner('outside-filter')];
    const records: EmployerLearningRecords = {
      [learnerKey(people[0])]: { status: 'ready', data: learning([{ completed: 1, total: 2 }, { completed: 0, total: 8 }]) },
      [learnerKey(people[1])]: { status: 'ready', data: learning([{ completed: 7, total: 10 }]) },
      [learnerKey(people[2])]: { status: 'ready', data: learning([{ completed: 1, total: 1 }]) },
    };
    const result = employerPerformance(people.slice(0, 2), records, {}, {});
    expect(result.rows.map(row => row.ksb)).toEqual([10, 70]);
    expect(result.rates[3]).toEqual({ value: 40, available: 2 });
  });

  it.each(([
    [],
    [null],
    [{ completed: 1, total: 1 }, null],
    [{ completed: 0, total: 0 }],
    [{ completed: Number.NaN, total: 10 }],
    [{ completed: 1, total: Number.POSITIVE_INFINITY }],
    [{ completed: -1, total: 10 }],
  ] satisfies OverviewModule['ksb'][][]).map(points => ({ points })))('keeps empty or incomplete module points unavailable: $points', ({ points }) => {
    const person = learner('one');
    const records: EmployerLearningRecords = { [learnerKey(person)]: { status: 'ready', data: learning(points) } };
    const result = employerPerformance([person], records, {}, {});
    expect(result.rows[0].ksb).toBeNull();
    expect(result.rates[3]).toEqual({ value: null, available: 0 });
    expect(result.performance).toEqual({ value: null, available: 0 });
  });

  it('preserves zero achievement and ignores modules explicitly mapped to zero points', () => {
    const person = learner('one');
    const records: EmployerLearningRecords = { [learnerKey(person)]: {
      status: 'ready', data: learning([{ completed: 0, total: 5 }, { completed: 0, total: 0 }]),
    } };
    expect(employerPerformance([person], records, {}, {}).rates[3]).toEqual({ value: 0, available: 1 });
  });

  it('excludes learners with incomplete mappings without hiding other learners or using their evidence ratio', () => {
    const people = [learner('known'), learner('incomplete', 'commercial'), learner('loading')];
    const records: EmployerLearningRecords = {
      [learnerKey(people[0])]: { status: 'ready', data: learning([{ completed: 3, total: 5 }]) },
      [learnerKey(people[1])]: { status: 'ready', data: learning([{ completed: 1, total: 1 }, null]) },
      [learnerKey(people[2])]: { status: 'loading' },
    };
    expect(employerPerformance(people, records, {}, {}).rates[3]).toEqual({ value: 60, available: 1 });
  });
});
