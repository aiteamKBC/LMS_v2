import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it } from 'vitest';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import { dashboardOverviewFixture } from '@/test/dashboardOverviewFixture';
import { EmployerLearnerAssessmentCell } from './EmployerLearnerAssessmentCell';

const learner = { id: '101', kind: 'commercial', name: 'Test learner' } as EmployerLearnerCard;
afterEach(cleanup);

function show(data = dashboardOverviewFixture(), moduleId?: string) {
  return render(<MemoryRouter><table><tbody><tr>
    <EmployerLearnerAssessmentCell employerId="9" learner={learner}
      resource={{ status: 'ready', data }} moduleId={moduleId} />
  </tr></tbody></table></MemoryRouter>);
}

describe('Employer assignment counts', () => {
  it('shows historical submissions even when the current module has no assignments', () => {
    const data = dashboardOverviewFixture();
    data.modules[0].assignments = { submitted: 0, total: 0 };
    data.legacyAssignments = { submitted: 12 };
    show(data);
    expect(screen.getByRole('link', { name: '12 legacy submissions' })).toHaveAttribute(
      'href', '/employers/9/learner/commercial/101?tab=assignments');
    expect(screen.queryByText('No assignments assigned yet')).not.toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  it('keeps historical counts separate from the current assignment denominator', () => {
    const data = dashboardOverviewFixture();
    data.modules[0].assignments = { submitted: 1, total: 4 };
    data.legacyAssignments = { submitted: 12 };
    show(data);
    expect(screen.getByText('Current: 1 / 4 submitted')).toBeVisible();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '25');
    expect(screen.getByRole('link', { name: '12 legacy submissions' })).toBeVisible();
  });

  it('filters current counts by module and labels historical counts as learner-wide', () => {
    const data = dashboardOverviewFixture();
    data.modules[0].assignments = { submitted: 1, total: 4 };
    data.modules.push({ ...data.modules[0], id: 'current:M2', assignments: { submitted: 3, total: 3 } });
    data.legacyAssignments = { submitted: 12 };
    show(data, 'current:M1');
    expect(screen.getByText('Current: 1 / 4 submitted')).toBeVisible();
    expect(screen.getByRole('link', { name: '12 legacy submissions (all modules)' })).toBeVisible();
  });

  it('only reports no assignments when both sources confirm zero', () => {
    const data = dashboardOverviewFixture();
    data.modules[0].assignments = { submitted: 0, total: 0 };
    data.legacyAssignments = { submitted: 0 };
    show(data);
    expect(screen.getByText('No assignments assigned yet')).toBeVisible();
  });

  it.each(['current', 'legacy', 'module'] as const)('keeps missing %s facts unavailable', missing => {
    const data = dashboardOverviewFixture();
    data.modules[0].assignments = { submitted: 0, total: 0 };
    data.legacyAssignments = { submitted: 0 };
    if (missing === 'current') delete data.modules[0].assignments;
    if (missing === 'legacy') delete data.legacyAssignments;
    show(data, missing === 'module' ? 'current:unknown' : undefined);
    expect(screen.getByText('Assignment data unavailable')).toBeVisible();
    expect(screen.queryByText('No assignments assigned yet')).not.toBeInTheDocument();
  });
});
