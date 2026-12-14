import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { OverviewModule } from '@/api/dashboardTabs';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { dashboardOverviewFixture } from '@/test/dashboardOverviewFixture';
import { EmployerModuleProgressTable } from './EmployerModuleProgressTable';

afterEach(cleanup);

const learner: EmployerLearnerCard = {
  id: 'one', kind: 'apprenticeship', name: 'Example Learner', email: 'learner@example.test',
  programme: 'Example programme', cohort: '', programmeStatus: 'Active', onboardingStatus: '',
  isActive: true, outstandingCount: 0, documentsTotal: 0,
  otjhProgress: { actual: null, planned: null, percent: null },
};

function show(hours: OverviewModule['hoursProgress'], kind = learner.kind, duplicate?: OverviewModule['hoursProgress']) {
  const data = dashboardOverviewFixture();
  data.modules[0].hoursProgress = hours;
  data.modules[0].employerSessionPlannedHours = hours?.planned;
  data.programme[0].percent = 97.55;
  if (duplicate !== undefined) {
    data.modules.push({ ...data.modules[0], id: 'second-source', hoursProgress: duplicate,
      employerSessionPlannedHours: duplicate?.planned });
    data.programme.push({ ...data.programme[0], id: 'second-source' });
  }
  render(<MemoryRouter><EmployerModuleProgressTable employerId="preview" learners={[{ ...learner, kind }]}
    records={{ [`${kind}:one`]: { status: 'ready', data } }} onRetry={() => {}} /></MemoryRouter>);
  return within(screen.getByRole('table'));
}

describe('employer module hours progress', () => {
  it('hides modules with a name before KSBs while keeping a module named KSBs', () => {
    const data = dashboardOverviewFixture();
    data.modules.push({ ...data.modules[0], id: 'ksbs-module', title: 'Marketing Manager Level 6-KsBs' });
    data.programme.push({ ...data.programme[0], id: 'ksbs-module', title: 'Marketing Manager Level 6-KsBs' });
    data.modules.push({ ...data.modules[0], id: 'ksbs-only', title: 'KSBs' });
    data.programme.push({ ...data.programme[0], id: 'ksbs-only', title: 'KSBs' });
    render(<MemoryRouter><EmployerModuleProgressTable employerId="preview" learners={[learner]}
      records={{ 'apprenticeship:one': { status: 'ready', data } }} onRetry={() => {}} /></MemoryRouter>);
    expect(screen.queryByRole('columnheader', { name: /Marketing Manager Level 6-KsBs/i })).not.toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'KSBs' })).toBeVisible();
    expect(screen.getAllByRole('columnheader')).toHaveLength(3);
    expect(screen.getByText('2 modules')).toBeVisible();
  });

  it.each(['apprenticeship', 'commercial'] as const)('shows the hours ratio and counts for %s learners', kind => {
    const table = show({ actual: 69, planned: 134 }, kind);
    const cell = table.getByRole('link', { name: /Example Learner.*51.49% hours progress.*69 \/ 134 hours/ });
    expect(cell).toHaveTextContent('51.49%');
    expect(cell).toHaveTextContent('69 / 134 hours');
    expect(cell).toHaveAttribute('href', `/employers/preview/learner/${kind}/one?tab=plan`);
    expect(table.queryByText('97.55%')).not.toBeInTheDocument();
  });

  it('uses combined hours for duplicate sources, with no change to activity progress', () => {
    const table = show({ actual: 6, planned: 10 }, 'apprenticeship', { actual: 6, planned: 30 });
    expect(table.getAllByRole('columnheader')).toHaveLength(2);
    expect(table.getByRole('link', { name: /30% hours progress.*12 \/ 40 hours/ })).toBeVisible();
  });

  it('uses session planned hours instead of the legacy planned-hours value', () => {
    const data = dashboardOverviewFixture();
    data.modules[0].hoursProgress = { actual: 6, planned: 100 };
    data.modules[0].employerSessionPlannedHours = 10;
    render(<MemoryRouter><EmployerModuleProgressTable employerId="preview" learners={[learner]}
      records={{ 'apprenticeship:one': { status: 'ready', data } }} onRetry={() => {}} /></MemoryRouter>);
    expect(screen.getByRole('link', { name: /60% hours progress.*6 \/ 10 hours/ })).toBeVisible();
  });

  it('does not fall back to legacy planned hours when the session target is missing', () => {
    const data = dashboardOverviewFixture();
    data.modules[0].hoursProgress = { actual: 6, planned: 100 };
    data.modules[0].employerSessionPlannedHours = null;
    render(<MemoryRouter><EmployerModuleProgressTable employerId="preview" learners={[learner]}
      records={{ 'apprenticeship:one': { status: 'ready', data } }} onRetry={() => {}} /></MemoryRouter>);
    const table = within(screen.getByRole('table'));
    expect(table.getByText('6 / — hours')).toBeVisible();
    expect(table.getByText('N/A')).toBeVisible();
  });

  it.each([
    { actual: 0, planned: 10, percent: '0%' },
    { actual: 10, planned: 10, percent: '100%' },
    { actual: 12.5, planned: 10, percent: '100%' },
  ])('preserves actual counts at $actual / $planned hours', ({ actual, planned, percent }) => {
    const table = show({ actual, planned });
    const cell = table.getByRole('link', { name: /hours progress/ });
    expect(within(cell).getByText(percent)).toBeVisible();
    expect(cell).toHaveTextContent(`${actual} / ${planned} hours`);
    expect(cell).toHaveAttribute('data-tone', actual >= planned ? 'complete' : 'start');
  });

  it.each([
    { hours: { actual: 6, planned: null }, label: '6 / — hours' },
    { hours: { actual: null, planned: 10 }, label: '— / 10 hours' },
    { hours: { actual: 6, planned: 0 }, label: '6 / 0 hours' },
    { hours: { actual: -1, planned: 10 }, label: '— / 10 hours' },
    { hours: { actual: Infinity, planned: 10 }, label: '— / 10 hours' },
    { hours: null, label: 'Hours unavailable' },
    { hours: undefined, label: 'Hours unavailable' },
  ])('keeps known hours visible without an activity fallback: $label ($hours)', ({ hours, label }) => {
    const table = show(hours);
    expect(table.getByText(label)).toBeVisible();
    expect(table.getByText('N/A')).toBeVisible();
    expect(table.queryByRole('link', { name: /hours progress/ })).not.toBeInTheDocument();
    expect(table.queryByText('97.55%')).not.toBeInTheDocument();
  });

  it('does not calculate a partial ratio when one duplicate has missing hours', () => {
    const table = show({ actual: 6, planned: 10 }, 'apprenticeship', { actual: null, planned: 30 });
    expect(table.getByText('— / 40 hours')).toBeVisible();
    expect(table.getByText('N/A')).toBeVisible();
  });

  it('distinguishes unenrolled modules, missing hours and zero hours, and filters learners', () => {
    const first = dashboardOverviewFixture();
    first.modules[0].hoursProgress = { actual: 0, planned: 10 };
    first.modules[0].employerSessionPlannedHours = 10;
    const second = dashboardOverviewFixture();
    second.modules[0] = { ...second.modules[0], id: 'other', title: 'Other module', hoursProgress: null };
    second.programme = [{ id: 'other', title: 'Other module', percent: 100 }];
    render(<MemoryRouter><EmployerModuleProgressTable employerId="preview"
      learners={[learner, { ...learner, id: 'two', name: 'Second Learner', email: 'second@example.test' }]}
      records={{ 'apprenticeship:one': { status: 'ready', data: first }, 'apprenticeship:two': { status: 'ready', data: second } }}
      onRetry={vi.fn()} /></MemoryRouter>);
    const table = within(screen.getByRole('table'));
    expect(table.getAllByText('Not enrolled')).toHaveLength(2);
    expect(table.getByText('0%')).toBeVisible();
    expect(table.getByText('N/A')).toBeVisible();
    expect(screen.getByLabelText('Hours and module status guide')).toHaveTextContent('Recorded / planned hours');
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'second@example.test' } });
    expect(table.queryByRole('link', { name: 'Example Learner' })).not.toBeInTheDocument();
    expect(table.getByRole('link', { name: 'Second Learner' })).toBeVisible();
  });
});
