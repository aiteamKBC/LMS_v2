import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
import ReviewsHome from './ReviewsHome';

const review: LearnerCalendarEvent = {
  id: 'review:1', eventKey: 'review:1', title: 'Progress Review', source: 'review', type: 'review',
  reviewTypeCode: 'progress_review', sequence: 1, status: 'not-scheduled',
  date: '2027-02-16', targetDate: '2027-02-16', scheduledDate: null, scheduledTime: null,
  durationMinutes: 60, coachName: 'Test Coach', coachEmail: 'coach@example.test',
  meetingProvider: '', meetingLink: '', notes: '',
};

afterEach(cleanup);

it('keeps learner booking available with the existing learner callbacks', async () => {
  const onSchedule = vi.fn();
  render(<MemoryRouter><ReviewsHome sessions={[review]} attendance={[]}
    learner={{ kind: 'apprenticeship', id: '11' }} today="2026-12-01"
    loading={false} error="" busy={false} canAct titleOf={event => event.title}
    onSchedule={onSchedule} onAttend={vi.fn()} onReport={vi.fn()} /></MemoryRouter>);
  await userEvent.click(screen.getByRole('button', { name: 'Book a time' }));
  expect(onSchedule).toHaveBeenCalledExactlyOnceWith(review);
  expect(screen.getByRole('link', { name: 'View review' })).toHaveAttribute('href',
    expect.stringContaining('/learner/progress-reviews/review%3A1'));
});

it('keeps employer review consumers read-only until they supply booking eligibility', () => {
  render(<MemoryRouter><ReviewsHome sessions={[review]} attendance={[]}
    learner={{ kind: 'commercial', id: '11' }} today="2026-12-01" viewerRole="employer"
    loading={false} error="" busy={false} canAct titleOf={event => event.title}
    onOpenReview={vi.fn()} onSchedule={vi.fn()} onAttend={vi.fn()} onReport={vi.fn()} /></MemoryRouter>);
  expect(screen.getByRole('button', { name: 'View review' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Book a time' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Record attendance' })).not.toBeInTheDocument();
});


it.each(['card', 'list'])('shows an Aptem appointment in the %s while preserving the booking callback', view => {
  const row: LearnerCalendarEvent = { ...review, id: 'imported-review:42', eventKey: 'imported-review:42',
    title: 'Progress Review 1', source: 'progress-review', reviewSource: 'aptem', status: 'scheduled',
    targetDate: '2026-12-16', scheduledDate: '2026-12-16', scheduledTime: null,
    importedReview: { id: '42', aptemReviewId: '42', name: 'Progress Review 1', type: 'Progress Review',
      reviewerName: 'Synthetic Coach', plannedDate: '2026-12-08', plannedTime: '12:00', completedDate: null,
      status: 'scheduled', extractionStatus: 'partial', detailsAvailable: false, sections: [] } };
  const before = structuredClone(row);
  const onSchedule = vi.fn();
  render(<MemoryRouter initialEntries={[`/learner/progress-reviews${view === 'list' ? '?view=all' : ''}`]}>
    <ReviewsHome sessions={[row]} attendance={[]} learner={{ kind: 'apprenticeship', id: '11' }}
      today="2026-12-08" timeZone="Europe/London" loading={false} error="" busy={false} canAct
      titleOf={event => event.title} onSchedule={onSchedule} onAttend={vi.fn()} onReport={vi.fn()} />
  </MemoryRouter>);
  const display = within(view === 'card' ? screen.getByRole('article', { name: 'Current review' })
    : screen.getByRole('link', { name: row.title }).closest('li')!);
  expect(display.getByText('Scheduled')).toBeVisible();
  expect(display.getByText('8 December 2026')).toBeVisible();
  expect(display.getByText('12:00 · Europe/London')).toBeVisible();
  expect(display.queryByText(/meeting time has not been booked/)).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Join meeting' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Reschedule meeting' })).not.toBeInTheDocument();
  fireEvent.click(display.getByRole('button', { name: 'Book a time' }));
  expect(onSchedule).toHaveBeenCalledExactlyOnceWith(row);
  expect(row).toEqual(before);
});
