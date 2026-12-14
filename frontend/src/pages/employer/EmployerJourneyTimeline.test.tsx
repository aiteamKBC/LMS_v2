import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import type { OverviewModule } from '@/api/dashboardTabs';
import { dashboardOverviewFixture } from '@/test/dashboardOverviewFixture';
import { EmployerJourneyTimeline } from './EmployerJourneyTimeline';

vi.mock('./useEmployerJourneyHolidays', () => ({
  useEmployerJourneyHolidays: () => ({ records: {}, retry: vi.fn() }),
}));
afterEach(cleanup);

const learner: EmployerLearnerCard = {
  id: 'one', kind: 'apprenticeship', name: 'Example Learner', email: 'learner@example.test',
  programme: 'Example programme', cohort: '', programmeStatus: 'Active', onboardingStatus: '',
  isActive: true, outstandingCount: 0, documentsTotal: 0, otjhProgress: { actual: null, planned: null, percent: null },
};

function showModule(hours: OverviewModule['hoursProgress'], activityPercent = 100, duplicateHours?: OverviewModule['hoursProgress']) {
  const data = dashboardOverviewFixture();
  data.modules[0].hoursProgress = hours;
  data.programme[0].percent = activityPercent;
  if (duplicateHours !== undefined) {
    data.modules.push({ ...data.modules[0], id: 'second-source', hoursProgress: duplicateHours });
    data.programme.push({ ...data.programme[0], id: 'second-source' });
  }
  render(<MemoryRouter><EmployerJourneyTimeline employerId="preview" learners={[learner]} filtered={[learner]}
    records={{ 'apprenticeship:one': { status: 'ready', data } }} onRetry={() => {}} /></MemoryRouter>);
  return screen.getByRole('article', { name: `${data.modules[0].title} journey segment` });
}

describe('journey module completion by planned hours', () => {
  it.each([
    { actual: 69, planned: 134, label: '51.49%', status: 'In progress' },
    { actual: 69.5, planned: 134, label: '51.87%', status: 'In progress' },
    { actual: 0, planned: 134, label: '0%', status: 'Not started' },
    { actual: 69, planned: null, label: 'Unavailable', status: 'Hours unavailable' },
    { actual: null, planned: 134, label: 'Unavailable', status: 'Hours unavailable' },
    { actual: 69, planned: 0, label: 'Unavailable', status: 'Hours unavailable' },
  ])('shows hours and individual activity progress: $actual / $planned', ({ actual, planned, label, status }) => {
    const module = showModule({ actual, planned }, 48.16);
    expect(within(module).queryByText(/Activity average/)).not.toBeInTheDocument();
    expect(within(module).queryByRole('progressbar', { name: 'Module activity average' })).not.toBeInTheDocument();
    expect(within(module).queryByText(/Hours average/)).not.toBeInTheDocument();
    const recorded = within(module).getByLabelText('Recorded OTJ hours');
    expect(recorded.querySelector('strong')).toHaveTextContent(actual == null ? '—' : String(actual));
    expect(recorded).toHaveTextContent('hours recorded');
    expect(recorded).not.toHaveTextContent('%');
    expect(within(module).queryByLabelText('Planned OTJ hours')).not.toBeInTheDocument();
    expect(within(module).queryByText(/hours planned|learners with planned hours/)).not.toBeInTheDocument();
    if (actual != null && planned != null && planned > 0) {
      expect(Number(within(module).getByRole('progressbar', { name: 'Module OTJ hours average' }).getAttribute('aria-valuenow')))
        .toBeCloseTo(actual / planned * 100);
    } else {
      expect(within(module).queryByRole('progressbar', { name: 'Module OTJ hours average' })).not.toBeInTheDocument();
    }
    fireEvent.focus(within(module).getByRole('button', { name: /Example Learner, Module, Activity progress 48.16%/ }));
    const tooltip = within(screen.getByRole('tooltip'));
    expect(tooltip.getByText(`Hours progress · ${status}`).nextElementSibling).toHaveTextContent(label);
    expect(tooltip.getByText('Activities completed').nextElementSibling).toHaveTextContent('1');
    if (actual != null && planned != null && planned > 0) {
      const bar = tooltip.getByRole('progressbar', { name: 'Example Learner, Module, OTJ hours progress' });
      expect(Number(bar.getAttribute('aria-valuenow'))).toBeCloseTo(actual / planned * 100);
      expect((bar.firstElementChild as HTMLElement).style.width).toBe(`${actual / planned * 100}%`);
    } else {
      expect(tooltip.queryByRole('progressbar')).not.toBeInTheDocument();
    }
  });

  it.each([10, 12])('marks a module complete at %s actual hours against 10 planned, independently of activities', actual => {
    const module = showModule({ actual, planned: 10 }, 0);
    expect(module).toHaveAttribute('data-complete', 'true');
    expect(within(module).getByText('Complete', { exact: true })).toBeVisible();
    expect(module).toHaveTextContent('Activities not started');
    expect(within(module).getByRole('progressbar', { name: 'Module OTJ hours average' })).toHaveAttribute('aria-valuenow', '100');
    expect(within(module).queryByRole('button', { name: /Example Learner/ })).not.toBeInTheDocument();
  });

  it.each([0, 9, 9.9999])('does not mark completed activities as a completed module with %s / 10 hours', actual => {
    const module = showModule({ actual, planned: 10 });
    expect(module).toHaveAttribute('data-complete', 'false');
    expect(within(module).queryByText('Complete', { exact: true })).not.toBeInTheDocument();
    expect(module).toHaveTextContent('Activities complete');
    expect(within(module).getByText(actual ? 'In progress' : 'Not started', { exact: true })).toBeVisible();
  });

  it.each([null, { actual: 10, planned: null }, { actual: null, planned: 10 }, { actual: 10, planned: 0 },
    { actual: 10, planned: -1 }, { actual: -1, planned: 10 }, { actual: Infinity, planned: 10 }])(
    'requires valid actual and positive planned hours: %j', hours => {
      const module = showModule(hours);
      expect(module).toHaveAttribute('data-complete', 'false');
      expect(within(module).getByText('Hours unavailable', { exact: true })).toBeVisible();
    },
  );

  it('compares combined hour totals instead of adding percentages for duplicate sources', () => {
    const module = showModule({ actual: 6, planned: 10 }, 100, { actual: 6, planned: 30 });
    expect(module).toHaveAttribute('data-complete', 'false');
    expect(within(module).getByRole('progressbar', { name: 'Module OTJ hours average' })).toHaveAttribute('aria-valuenow', '30');
    expect(within(module).getByText('In progress', { exact: true })).toBeVisible();
    expect(within(module).getByLabelText('Recorded OTJ hours')).toHaveTextContent('12 hours recorded');
    expect(within(module).queryByLabelText('Planned OTJ hours')).not.toBeInTheDocument();
  });

  it.each([
    { actual: 6, planned: null, recorded: '6', target: '—' },
    { actual: null, planned: 10, recorded: '—', target: '10' },
    { actual: 0, planned: 0, recorded: '0', target: '0' },
    { actual: null, planned: null, recorded: '—', target: '—' },
  ])('retains available hour values without inventing a percentage: $actual / $planned', ({ actual, planned, recorded, target }) => {
    const module = showModule({ actual, planned });
    expect(within(module).getByLabelText('Recorded OTJ hours')).toHaveTextContent(`${recorded} hours recorded`);
    expect(within(module).queryByLabelText('Planned OTJ hours')).not.toBeInTheDocument();
    expect(within(module).queryByText(/Hours average/)).not.toBeInTheDocument();
    expect(within(module).queryByRole('progressbar', { name: 'Module OTJ hours average' })).not.toBeInTheDocument();
    expect(module).toHaveAttribute('data-complete', 'false');
    fireEvent.focus(within(module).getByRole('button', { name: /Example Learner/ }));
    const tooltip = within(screen.getByRole('tooltip'));
    expect(tooltip.getByText('OTJ hours').nextElementSibling).toHaveTextContent(
      actual == null && planned == null ? 'Unavailable' : `${recorded} / ${target}`,
    );
  });

  it('shows partial group totals with the coverage of each value', () => {
    const first = dashboardOverviewFixture(), second = dashboardOverviewFixture();
    first.modules[0].hoursProgress = { actual: 6, planned: 10 };
    second.modules[0].hoursProgress = { actual: null, planned: 20 };
    const learners = [learner, { ...learner, id: 'two', name: 'Second Learner' }];
    render(<MemoryRouter><EmployerJourneyTimeline employerId="preview" learners={learners} filtered={learners}
      records={{ 'apprenticeship:one': { status: 'ready', data: first }, 'apprenticeship:two': { status: 'ready', data: second } }}
      onRetry={() => {}} /></MemoryRouter>);
    const module = screen.getByRole('article', { name: 'Module journey segment' });
    expect(within(module).getByLabelText('Recorded OTJ hours')).toHaveTextContent('6 hours recorded');
    expect(within(module).queryByLabelText('Planned OTJ hours')).not.toBeInTheDocument();
    expect(within(module).getByText('1 / 2 learners with recorded hours')).toBeVisible();
    expect(within(module).queryByText(/learners with planned hours/)).not.toBeInTheDocument();
    expect(within(module).getByRole('progressbar', { name: 'Module OTJ hours average' })).toHaveAttribute('aria-valuenow', '60');
    expect(module).toHaveAttribute('data-complete', 'false');
  });

  it.each([false, true])('shows one learner marker across unfinished modules, including overlapping schedules (%s)', overlap => {
    const data = dashboardOverviewFixture();
    const titles = ['Earlier unfinished', 'Completed by hours', 'Current unfinished'];
    data.modules = titles.map((title, index) => ({ ...data.modules[0], id: String(index), title,
      start: `2026-0${index + 1}-01`, end: overlap ? '2026-12-31' : `2026-0${index + 1}-28`,
      hoursProgress: { actual: index === 1 ? 12 : 5, planned: 10 } }));
    data.programme = data.modules.map(module => ({ id: module.id, title: module.title, percent: 50 }));
    render(<MemoryRouter><EmployerJourneyTimeline employerId="preview" learners={[learner]} filtered={[learner]}
      records={{ 'apprenticeship:one': { status: 'ready', data } }} onRetry={() => {}} /></MemoryRouter>);
    expect(screen.getAllByRole('button', { name: /Example Learner, .*Activity progress/ })).toHaveLength(1);
    expect(within(screen.getByRole('article', { name: 'Current unfinished journey segment' }))
      .getByRole('button', { name: /Example Learner/ })).toBeVisible();
    const completed = screen.getByRole('article', { name: 'Completed by hours journey segment' });
    expect(completed).toHaveAttribute('data-complete', 'true');
    expect(within(completed).queryByRole('button', { name: /Example Learner/ })).not.toBeInTheDocument();
    expect(screen.queryByText('Parallel study timeline')).not.toBeInTheDocument();
  });
});
