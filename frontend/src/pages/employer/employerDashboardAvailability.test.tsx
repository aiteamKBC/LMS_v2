import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { EmployerDashboardMetrics, EmployerLearnerCard } from '@/api/employerPortal';
import { EmployerDashboard } from './EmployerDashboard';
import { riskOf, type Loadable } from './employerDashboardData';

vi.mock('./useEmployerLearningSummary', () => ({
  useEmployerLearningSummary: () => ({ records: {}, loading: false, retry: vi.fn() }),
}));
vi.mock('./EmployerMeetings', () => ({ EmployerMeetings: () => null }));
vi.mock('./EmployerSignatures', () => ({ EmployerSignatures: () => null }));
vi.mock('./EmployerJourneyTimeline', () => ({ EmployerJourneyTimeline: () => null }));
afterEach(cleanup);

const learner: EmployerLearnerCard = {
  id: '101', kind: 'apprenticeship', name: 'Example Learner', email: 'learner@example.test',
  programme: 'Example programme', cohort: '', programmeStatus: 'Active', onboardingStatus: '',
  isActive: true, otjhRisk: 'at-risk', outstandingCount: 0, documentsTotal: 0,
  otjhProgress: { actual: 0, planned: 100, percent: 0 },
};

function show(metrics: Loadable<EmployerDashboardMetrics>, view: 'home' | 'learners' = 'learners') {
  render(<MemoryRouter><EmployerDashboard view={view}
    data={{ employer: { id: '9', name: 'Example employer', email: '', employerGroupNames: [] }, learners: [learner], outstandingTotal: 0 }}
    metrics={metrics} programmeMetrics={metrics} attendance={{}} reviews={{}} reviewSummaries={{}} onRetry={vi.fn()} />
  </MemoryRouter>);
}

describe('available OTJ status from the initial employer list', () => {
  it.each(['loading', 'error'] as const)('shows available home summary counts when metrics are %s', status => {
    show({ status }, 'home');
    const summary = within(screen.getByRole('region', { name: 'Learner summary' }));
    expect(summary.getByRole('button', { name: /AT RISK: 1\. Saved learner OTJ status/ })).toBeVisible();
    expect(summary.getByRole('button', { name: /ON TRACK: 0\. Saved learner OTJ status/ })).toBeVisible();
    expect(summary.getByRole('button', { name: /Needs attention: 1\. Saved learner OTJ status/ })).toBeVisible();
  });

  it.each(['loading', 'error'] as const)('keeps saved status in the chart, table and filter when metrics are %s', async status => {
    show({ status });
    const overview = within(screen.getByRole('region', { name: 'Learner progress overview' }));
    expect(overview.getByRole('img')).toHaveAccessibleName('On track: 0, Needs attention: 0, At risk: 1, Not available: 0');
    const table = within(screen.getByRole('region', { name: 'Employer learners' }));
    expect(table.getByText('At risk')).toBeVisible();
    expect(table.queryByText('OTJ status unavailable')).not.toBeInTheDocument();
    expect(table.getByRole('progressbar', { name: 'Example Learner OTJ progress' })).toHaveAttribute('aria-valuenow', '0');
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Progress' }), 'at-risk');
    expect(table.getByRole('link', { name: 'View Example Learner' })).toBeVisible();
  });

  it('prefers a freshly fetched status, including explicit unavailability', () => {
    const row = { programme: null, otjh: null, attendance: null, risk: 'unavailable' as const };
    expect(riskOf({ asOf: '', learners: { '101': row } }, learner)).toBe('unavailable');
    expect(riskOf({ asOf: '', learners: { '101': { ...row, risk: 'on-track' } } }, learner)).toBe('on-track');
  });

  it('uses list status for a missing metric row without borrowing another learner status', () => {
    expect(riskOf({ asOf: '', learners: {} }, learner)).toBe('at-risk');
    expect(riskOf(undefined, { ...learner, id: '102', otjhRisk: undefined })).toBe('unavailable');
  });

  it('preserves inactive learner classification and compatibility with older responses', () => {
    expect(riskOf(undefined, { ...learner, isActive: false })).toBe('unavailable');
    expect(riskOf(undefined, { ...learner, otjhRisk: undefined })).toBe('unavailable');
  });
});
