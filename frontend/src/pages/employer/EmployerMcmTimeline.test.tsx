import { cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { EmployerLearnerCard, EmployerMcmTimelineEvent } from '@/api/employerPortal';
import { EmployerMcmTimeline } from './EmployerMcmTimeline';

const api = vi.hoisted(() => ({ mcm: vi.fn() }));
vi.mock('@/api/employerPortal', () => ({ fetchEmployerMcmTimeline: (...args: unknown[]) => api.mcm(...args) }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const learner: EmployerLearnerCard = {
  id: '11', kind: 'apprenticeship', name: 'Example Learner', email: 'learner@example.test',
  programme: '', cohort: '', programmeStatus: 'Active', onboardingStatus: '', isActive: true,
  outstandingCount: 0, documentsTotal: 0, otjhProgress: { actual: null, planned: null, percent: null },
};
const event: EmployerMcmTimelineEvent = {
  eventKey: 'mcm-9', sequence: 9, occurrenceNumber: 9, status: 'scheduled', bookingStatus: 'scheduled',
  date: '2026-11-27', targetDate: '2026-11-27', scheduledDate: '2026-11-27',
};

function show(events: EmployerMcmTimelineEvent[]) {
  api.mcm.mockResolvedValue({ events });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  render(<QueryClientProvider client={client}><EmployerMcmTimeline employerId="8" learner={learner} /></QueryClientProvider>);
}

describe('employer MCM timeline attendance', () => {
  it('shows 27 November as attended while its booking still says scheduled', async () => {
    show([{ ...event, reviewAttendance: 'attended' }, {
      ...event, eventKey: 'mcm-11', sequence: 11, occurrenceNumber: 11,
      date: '2026-12-26', targetDate: '2026-12-26', scheduledDate: '2026-12-26', reviewAttendance: null,
    }]);
    expect(await screen.findByRole('listitem', { name: 'MCM 9, Attended, 27 Nov 2026' })).toHaveAttribute('data-tone', 'attended');
    expect(screen.getByRole('listitem', { name: 'MCM 11, Scheduled, 26 Dec 2026' })).toHaveAttribute('data-tone', 'scheduled');
    expect(api.mcm).toHaveBeenCalledWith('8', 'apprenticeship', '11', expect.any(AbortSignal));
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it.each([
    { overrides: { reviewAttendance: null }, tone: 'scheduled', label: 'Scheduled' },
    { overrides: {}, tone: 'scheduled', label: 'Scheduled' },
    { overrides: { status: 'completed' }, tone: 'attended', label: 'Attended' },
    { overrides: { bookingStatus: 'completed' }, tone: 'attended', label: 'Attended' },
    { overrides: { status: 'awaiting-signature' }, tone: 'awaiting-signature', label: 'Awaiting signatures' },
    { overrides: { status: 'in-progress' }, tone: 'in-progress', label: 'In progress' },
    { overrides: { status: 'not-scheduled', bookingStatus: 'not-scheduled', scheduledDate: null }, tone: 'planned', label: 'Planned' },
  ])('preserves $label without inferring attendance from a past date ($overrides)', async ({ overrides, tone, label }) => {
    show([{ ...event, ...overrides }]);
    expect(await screen.findByRole('listitem', { name: `MCM 9, ${label}, 27 Nov 2026` })).toHaveAttribute('data-tone', tone);
  });
});
