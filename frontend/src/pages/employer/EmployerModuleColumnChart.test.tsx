import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { dashboardOverviewFixture } from '@/test/dashboardOverviewFixture';
import { learnerKey } from './employerDashboardData';
import { EmployerModuleColumnChart } from './EmployerModuleColumnChart';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';
import { employerPerformance, modulePerformance } from './employerPerformanceData';

const learner = (id: string, kind: EmployerLearnerCard['kind'] = 'apprenticeship'): EmployerLearnerCard => ({
  id, kind, name: `Learner ${id}`, email: `${id}@example.test`, programme: 'Programme', cohort: '',
  programmeStatus: 'Active', onboardingStatus: '', isActive: true, outstandingCount: 0, documentsTotal: 0,
  otjhProgress: { actual: null, planned: null, percent: null },
});

describe('subject assignment submissions', () => {
  it.each(['apprenticeship', 'commercial'] as const)('shows Aptem submissions on each assigned %s delivery', kind => {
    const person = learner('one', kind);
    const data = learning([
      { id: 'juliane', title: 'Juliane - Strategy and Planning - Oct 2025', start: '2025-10-01' },
      { id: 'charl', title: 'Charl - Strategy and Planning - Oct 2025', start: '2025-10-01' },
    ]);
    data.modules.forEach(row => { row.assignments = { submitted: 0, total: 0,
      subject: { key: 'strategy and planning', submitted: 1, total: 2 } }; });
    const records: EmployerLearningRecords = { [learnerKey(person)]: { status: 'ready', data } };
    render(<EmployerModuleColumnChart learners={[person]} records={records} />);
    const bars = screen.getAllByRole('meter', { name: 'Assignment submission' });
    expect(bars).toHaveLength(2);
    bars.forEach(bar => expect(bar).toHaveAttribute('aria-valuenow', '50'));
    expect(modulePerformance([person], records, '').measures[2].value).toBe(50);
    // The same historical work must not inflate the learner-wide submission card.
    expect(employerPerformance([person], records, {}, {}).submissions.value).toBe(0);
  });

  it('counts the same subject once when source modules share one chart title', () => {
    const person = learner('one');
    const data = learning([
      { id: 'old', title: 'Strategy and Planning', start: '2025-10-01' },
      { id: 'new', title: 'Strategy and Planning', start: '2025-10-01' },
    ]);
    data.modules.forEach(row => { row.assignments = { submitted: 0, total: 0,
      subject: { key: 'strategy and planning', submitted: 1, total: 2 } }; });
    render(<EmployerModuleColumnChart learners={[person]} records={{ [learnerKey(person)]: { status: 'ready', data } }} />);
    expect(screen.getByRole('meter', { name: 'Assignment submission' })).toHaveAttribute('aria-valuenow', '50');
  });

  it('preserves native assignments, shows zero submissions, and leaves missing data unavailable', () => {
    const person = learner('one');
    const data = learning([
      { id: 'native', title: 'Native module', start: '' },
      { id: 'zero', title: 'Unsubmitted subject', start: '' },
      { id: 'unknown', title: 'Unknown subject', start: '' },
    ]);
    data.modules[0].assignments = { submitted: 1, total: 2, subject: { key: 'native', submitted: 2, total: 2 } };
    data.modules[1].assignments = { submitted: 0, total: 0, subject: { key: 'zero', submitted: 0, total: 1 } };
    delete data.modules[2].assignments;
    render(<EmployerModuleColumnChart learners={[person]} records={{ [learnerKey(person)]: { status: 'ready', data } }} />);
    expect(within(screen.getByRole('group', { name: 'Native module' })).getByRole('meter', { name: 'Assignment submission' }))
      .toHaveAttribute('aria-valuenow', '50');
    expect(within(screen.getByRole('group', { name: 'Unsubmitted subject' })).getByRole('meter', { name: 'Assignment submission' }))
      .toHaveAttribute('aria-valuenow', '0');
    expect(within(screen.getByRole('group', { name: 'Unknown subject' })).getByRole('img', { name: 'Assignment submission: Unavailable' }))
      .toBeInTheDocument();
  });
});

function learning(rows: { id: string; title: string; start: string }[]) {
  const data = dashboardOverviewFixture();
  data.modules = rows.map(row => ({ ...data.modules[0], ...row }));
  data.programme = rows.map(row => ({ id: row.id, title: row.title, percent: 50 }));
  return data;
}

const titles = () => within(screen.getByRole('group', { name: 'Module performance column chart' }))
  .getAllByRole('heading', { level: 3 }).map(heading => heading.textContent);

afterEach(cleanup);

describe('module performance chronology', () => {
  it.each(['apprenticeship', 'commercial'] as const)('orders %s modules by start date and leaves undated modules last', kind => {
    const person = learner('one', kind);
    const data = learning([
      { id: 'undated', title: 'A undated module', start: '' },
      { id: 'late', title: 'AI In Marketing', start: '2026-11-01' },
      { id: 'middle', title: 'Marketing Strategy&Planning', start: '2026-10-01' },
      { id: 'early', title: 'Definition Of Marketing', start: '2026-09-01' },
    ]);
    const original = structuredClone(data);
    render(<EmployerModuleColumnChart learners={[person]} records={{ [learnerKey(person)]: { status: 'ready', data } }} />);
    expect(titles()).toEqual(['Definition Of Marketing', 'Marketing Strategy&Planning', 'AI In Marketing', 'A undated module']);
    expect(data).toEqual(original);
  });

  it('uses the earliest date across learners without duplicating modules or depending on learner order', () => {
    const people = [learner('one'), learner('two', 'commercial')];
    const shared = { id: 'shared', title: 'Shared module', start: '2026-12-01' };
    const records: EmployerLearningRecords = {
      [learnerKey(people[0])]: { status: 'ready', data: learning([
        shared, { id: 'middle', title: 'Middle module', start: '2026-10-01' },
      ]) },
      [learnerKey(people[1])]: { status: 'ready', data: learning([{ ...shared, id: 'other-copy', start: '2026-09-01' }]) },
    };
    const { rerender } = render(<EmployerModuleColumnChart learners={people} records={records} />);
    expect(titles()).toEqual(['Shared module', 'Middle module']);
    rerender(<EmployerModuleColumnChart learners={[...people].reverse()} records={records} />);
    expect(titles()).toEqual(['Shared module', 'Middle module']);
    rerender(<EmployerModuleColumnChart learners={people} records={records} moduleId="other-copy" />);
    expect(titles()).toEqual(['Shared module']);
    expect(screen.getAllByRole('meter')).toHaveLength(3);
  });

  it('preserves programme order for equal or missing dates', () => {
    const person = learner('one');
    const data = learning([
      { id: 'z', title: 'Z module', start: '2026-09-01' },
      { id: 'a', title: 'A module', start: '2026-09-01' },
      { id: 'unknown-z', title: 'Z undated', start: '' },
      { id: 'unknown-a', title: 'A undated', start: '' },
    ]);
    render(<EmployerModuleColumnChart learners={[person]} records={{ [learnerKey(person)]: { status: 'ready', data } }} />);
    expect(titles()).toEqual(['Z module', 'A module', 'Z undated', 'A undated']);
  });
});
