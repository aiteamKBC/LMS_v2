import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReviewInstanceFormDefinition } from '@/api/reviewInstances';
import { fetchReviewInstanceForm } from '@/api/reviewInstances';
import { LearnerReviewInstanceForm } from './LearnerReviewInstanceForm';
import { ReviewInstanceModal } from '@/pages/coach/shared/ReviewInstanceModal';

vi.mock('@/api/reviewInstances', async original => ({
  ...await original<typeof import('@/api/reviewInstances')>(), fetchReviewInstanceForm: vi.fn(),
}));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({
  email: 'coach@example.test', name: 'Example Coach', isInitialized: true, isViewingAsCoach: false,
}) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));

afterEach(() => { cleanup(); vi.clearAllMocks(); });

function definition(family: string): ReviewInstanceFormDefinition {
  return {
    source: 'aptem', migratedForm: true, formAvailable: true, readOnly: true, localStatus: 'completed',
    instance: { id: 'imported-review:1', reviewTemplateId: '', learnerId: 1, programmeId: 'programme-1',
      occurrenceNumber: null, status: 'completed', targetDate: '2026-12-02', startedAt: null, completedAt: null },
    template: { id: '', name: `Phase B.5 validation ${family}`, reviewFamily: family,
      reviewTypeCode: family === 'MCM' ? 'aptem_mcm' : 'aptem_progress_review', topic: 'Risk Management',
      signatures: { advisor: false, participant: false, employer: false, referrer: false },
      visibleTo: { advisor: true, participant: true, employer: true, referrer: false },
      recurrence: { interval: 0, unit: 'none' }, notifications: {}, allowEditingPriorDays: 0 },
    sections: [], signatures: { advisor: { required: false, signed: false }, participant: { required: false, signed: false },
      employer: { required: false, signed: false }, referrer: { required: false, signed: false } },
    manualOverride: null,
  };
}

const families = [['MCM', 'Monthly Coaching Meeting'], ['PR', 'Progress Review'], ['PR_SKILLS_RADAR', 'Progress Review + Skills Radar']];

it.each(families)('shows the public %s title on the actual coach form', async (family, title) => {
  const data = definition(family);
  vi.mocked(fetchReviewInstanceForm).mockResolvedValue(data);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><ReviewInstanceModal instanceId={data.instance.id}
    onClose={vi.fn()} presentation="page" /></MemoryRouter></QueryClientProvider>);
  expect(await screen.findByRole('heading', { name: title, level: 1 })).toBeVisible();
  expect(screen.getByText('Risk Management')).toBeVisible();
  expect(screen.queryByText(/Phase B\.5|#null|#undefined/)).not.toBeInTheDocument();
  expect(data.template.name).toBe(`Phase B.5 validation ${family}`);
});

it.each(['participant', 'employer'] as const)('uses identical naming for the %s form without changing its data', viewerRole => {
  const data = definition('PR_SKILLS_RADAR');
  render(<MemoryRouter><LearnerReviewInstanceForm definition={data} viewerRole={viewerRole} /></MemoryRouter>);
  expect(screen.getByTestId('learner-review-instance-title')).toHaveTextContent(/^Progress Review \+ Skills Radar$/);
  expect(screen.getByText('Risk Management')).toBeVisible();
  expect(screen.queryByText(/Phase B\.5|#null|#undefined/)).not.toBeInTheDocument();
  expect(data.template.name).toBe('Phase B.5 validation PR_SKILLS_RADAR');
});

it('shows saved imported PR + Skills Radar targets and prior outcomes to the learner', () => {
  const data = definition('PR_SKILLS_RADAR');
  data.sections = [{ id: 'targets', title: 'Progress Targets & Actions', estimatedMinutes: 0,
    displayOrder: 1, enabled: true, fields: [{ id: 'agreed',
      title: 'Agreed progress targets & actions from this review.', fieldType: 'text_multiline',
      required: true, displayOrder: 1, configuration: {}, answer: 'Complete module two' }] }];
  data.reviewPlanning = {
    targets: [{ id: 'new-goal', focus: 'Complete module two', evidence: 'Portfolio item two',
      dueAt: '2027-01-15T10:00:00Z' }], legacyTargets: [],
    previousInstanceId: 'imported-review:prior',
    previousTargets: [{ id: 'old-goal', focus: 'Complete module one', evidence: 'Portfolio item one',
      dueAt: '2026-12-15T10:00:00Z' }], previousOutcomes: { 'old-goal': 'achieved' },
  };
  render(<MemoryRouter><LearnerReviewInstanceForm definition={data} /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: /Targets agreed in the previous Progress Review/ }));
  expect(screen.getByText(/Complete module two/)).toBeVisible();
  expect(screen.getByText('Achieved')).toBeVisible();
});
