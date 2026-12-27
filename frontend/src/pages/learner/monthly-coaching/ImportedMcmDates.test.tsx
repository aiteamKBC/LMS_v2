import { render, screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
import ImportedMcmDates from './ImportedMcmDates';

const meeting: LearnerCalendarEvent = {
  id: 'imported-review:2', eventKey: 'imported-review:2', title: 'Monthly Coaching Meeting 2',
  source: 'mcr', type: 'coaching', reviewSource: 'aptem', sequence: 2, status: 'scheduled',
  date: '2027-01-12', targetDate: '2026-11-25', scheduledDate: '2027-01-12', scheduledTime: '14:00',
  durationMinutes: 60, coachName: 'Synthetic Coach', coachEmail: 'coach@example.test',
  meetingProvider: '', meetingLink: '', notes: '',
  importedReview: {
    id: '2', aptemReviewId: 'source-2', name: 'Monthly Coaching Meeting 2',
    type: 'Monthly Coaching Meeting', reviewerName: 'Synthetic Coach',
    targetDate: '2026-11-25', plannedDate: '2027-01-12', plannedTime: '14:00',
    aptemDateVerified: true, completedDate: null, status: 'scheduled',
    extractionStatus: 'partial', detailsAvailable: false, sections: [],
  },
};

it('shows the original target separately from the verified Aptem appointment on the MCM detail page', () => {
  render(<ImportedMcmDates session={meeting} />);
  const dates = within(screen.getByRole('region', { name: 'Aptem MCM dates' }));
  expect(dates.getByText('Original target date')).toBeVisible();
  expect(dates.getByText('25 November 2026')).toBeVisible();
  expect(dates.getByText('Scheduled in Aptem')).toBeVisible();
  expect(dates.getByText('12 January 2027')).toBeVisible();
  expect(dates.getByText('14:00 · Europe/London')).toBeVisible();
});

it('does not present an unverified Aptem date as a confirmed appointment', () => {
  render(<ImportedMcmDates session={{ ...meeting, importedReview: {
    ...meeting.importedReview!, aptemDateVerified: false,
  } }} />);
  expect(screen.getByText('Date not verified')).toBeVisible();
  expect(screen.queryByText('12 January 2027')).not.toBeInTheDocument();
});
