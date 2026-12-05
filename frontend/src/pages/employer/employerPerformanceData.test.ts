import { describe, expect, it } from 'vitest';
import type { OverviewModule } from '@/api/dashboardTabs';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { dashboardOverviewFixture } from '@/test/dashboardOverviewFixture';
import { learnerKey } from './employerDashboardData';
import { employerPerformance, modulePerformance } from './employerPerformanceData';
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
