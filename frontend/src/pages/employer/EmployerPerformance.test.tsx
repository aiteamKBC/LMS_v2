import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { dashboardOverviewFixture } from '@/test/dashboardOverviewFixture';
import { EmployerPerformanceCards } from './EmployerPerformance';
import type { EmployerLearningRecords } from './useEmployerLearningSummary';

const person: EmployerLearnerCard = { id: 'one', kind: 'apprenticeship', name: 'Example learner', email: 'learner@example.test',
  programme: 'Example programme', cohort: '', programmeStatus: 'Active', onboardingStatus: '', isActive: true,
  outstandingCount: 0, documentsTotal: 0, otjhProgress: { actual: null, planned: null, percent: null } };
function show(records: EmployerLearningRecords, learners = [person]) {
  return render(<MemoryRouter><EmployerPerformanceCards employerId="example" learners={learners} records={records}
    attendance={{ 'apprenticeship:one': { status: 'ready', data: null } }} reviews={{}} /></MemoryRouter>);
}
beforeEach(() => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) { this.open = true; } });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value: function (this: HTMLDialogElement) { this.open = false; } });
});
afterEach(cleanup);

describe('employer KSB availability', () => {
  it('displays known KSB progress with a partial label, mapped points and affected modules', async () => {
    const data = dashboardOverviewFixture();
    data.modules[0].ksb = null;
    data.modules[0].title = 'Example module';
    data.modules[0].ksbMapping = { missingActivities: 3, mappedCompleted: 8, mappedTotal: 15 };
    show({ 'apprenticeship:one': { status: 'ready', data } });
    const card = screen.getByRole('button', { name: 'Average KSBs: 53.3% (partial data)' });
    expect(card).toHaveTextContent('Partial data');
    expect(card).toHaveTextContent('8 / 15 mapped points');
    expect(card).toHaveTextContent('3 activities unresolved');
    expect(card).not.toHaveAttribute('aria-busy');
    expect(card).toHaveTextContent('53.3%');
    await userEvent.click(card);
    const dialog = within(screen.getByRole('dialog', { name: 'Average KSBs' }));
    expect(dialog.getByText('53.3% · Partial data')).toBeVisible();
    expect(dialog.getByText('Known points: 8 achieved of 15 mapped. The full required total is unknown.')).toBeVisible();
    await userEvent.click(dialog.getByText('1 module needs attention'));
    expect(dialog.getByText('Example module')).toBeVisible();
    expect(dialog.getByText('3 activities need KSB mapping')).toBeVisible();
    expect(dialog.getByRole('link', { name: 'View learner' })).toHaveAttribute('href', '/employers/example/learner/apprenticeship/one?tab=plan');
    await userEvent.click(dialog.getByRole('button', { name: 'Close Average KSBs' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(card).toHaveFocus();
  });

  it('averages complete and partial mapped progress across the visible learners', () => {
    const incomplete = dashboardOverviewFixture();
    incomplete.modules[0].ksb = null;
    incomplete.modules[0].ksbMapping = { missingActivities: 3, mappedCompleted: 8, mappedTotal: 15 };
    const complete = dashboardOverviewFixture();
    complete.modules[0].ksb = { completed: 0, total: 5 };
    show({ 'apprenticeship:one': { status: 'ready', data: incomplete }, 'commercial:two': { status: 'ready', data: complete } },
      [person, { ...person, id: 'two', kind: 'commercial' }]);
    expect(screen.getByRole('button', { name: 'Average KSBs: 26.7% (partial data)' })).toHaveTextContent('2 of 2 learners · Partial data');
  });

  it('keeps wholly unknown mapping requirements unknown instead of fabricating zero', () => {
    const data = dashboardOverviewFixture();
    data.modules[0].ksb = null;
    data.modules[0].ksbMapping = { missingActivities: 3, mappedCompleted: 0, mappedTotal: 0 };
    show({ 'apprenticeship:one': { status: 'ready', data } });
    expect(screen.getByRole('button', { name: 'Average KSBs: Mapping needed' })).toHaveTextContent('3 activities need mapping');
    expect(screen.queryByRole('button', { name: /Average KSBs: 0%/ })).not.toBeInTheDocument();
  });

  it.each([
    [{}, 'Loading'],
    [{ 'apprenticeship:one': { status: 'error' } }, 'Load failed'],
  ] satisfies [EmployerLearningRecords, string][])('distinguishes pending and failed requests', (records, label) => {
    show(records);
    const card = screen.getByRole('button', { name: `Average KSBs: ${label}` });
    if (label === 'Loading') expect(card).toHaveAttribute('aria-busy', 'true');
    else expect(card).not.toHaveAttribute('aria-busy');
    expect(card).not.toHaveTextContent('Mapping needed');
  });

  it('distinguishes no modules from modules explicitly assigned no KSB points', () => {
    const data = dashboardOverviewFixture();
    data.modules[0].ksb = { completed: 0, total: 0 };
    const view = show({ 'apprenticeship:one': { status: 'ready', data } });
    expect(screen.getByRole('button', { name: 'Average KSBs: No KSB points' })).toBeVisible();
    view.unmount();
    data.modules = [];
    show({ 'apprenticeship:one': { status: 'ready', data } });
    expect(screen.getByRole('button', { name: 'Average KSBs: No assigned modules' })).toBeVisible();
  });
});
