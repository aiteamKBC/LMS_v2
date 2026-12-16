import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { LearnerCalendarEvent, LearnerReviewDefinition } from '@/api/learnerCalendar';
import ReviewsHome from './ReviewsHome';

const review: LearnerCalendarEvent = {
  id: 'review:1', eventKey: 'review:1', title: 'Progress Review', source: 'review', type: 'review',
  reviewTypeCode: 'progress_review', sequence: 1, status: 'not-scheduled',
  date: '2027-02-16', targetDate: '2027-02-16', scheduledDate: null, scheduledTime: null,
  durationMinutes: 60, coachName: 'Test Coach', coachEmail: 'coach@example.test',
  meetingProvider: '', meetingLink: '', notes: '',
};

afterEach(cleanup);

it('opens the submitted imported review that needs the learner signature ahead of a future review', () => {
  const key = 'imported-review:42';
  const submitted: LearnerCalendarEvent = {
    ...review, id: key, eventKey: key, formEventKey: key, migratedForm: true, reviewSource: 'aptem',
    status: 'awaiting-signature', effectiveLmsStatus: 'awaiting-signature', scheduledDate: '2026-12-01',
    importedReview: { id: '42', aptemReviewId: '42', name: 'December review', type: 'Progress Review',
      reviewerName: 'Synthetic Coach', plannedDate: '2026-12-01', plannedTime: null, targetDate: '2026-12-01',
      completedDate: null, status: 'scheduled', extractionStatus: 'partial', detailsAvailable: false, sections: [] },
  };
  const definition = { instance: { status: 'awaiting-signature' }, signatures: {
    advisor: { required: true, signed: true }, participant: { required: true, signed: false },
    employer: { required: true, signed: false },
  } } as LearnerReviewDefinition;
  render(<MemoryRouter><ReviewsHome sessions={[review, submitted]} attendance={[]} definitions={{ [key]: definition }}
    learner={{ kind: 'commercial', id: '11' }} today="2026-12-09" loading={false} error="" busy={false}
    canAct titleOf={event => event.title} onSchedule={vi.fn()} onAttend={vi.fn()} onReport={vi.fn()} /></MemoryRouter>);
  const card = within(screen.getByRole('article', { name: 'Current review' }));
  expect(card.getByText('Your signature is needed')).toBeVisible();
  expect(card.getByRole('link', { name: 'Read & sign' })).toHaveAttribute('href', expect.stringContaining(encodeURIComponent(key)));
});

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
      reviewerName: 'Synthetic Coach', plannedDate: '2026-12-08', plannedTime: '12:00', targetDate: '2026-11-25', completedDate: null,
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
  const timeline = within(screen.getByRole('region', { name: 'Scroll through progress review meetings' }));
  expect(timeline.getByText('8 Dec 2026')).toBeVisible();
  expect(timeline.queryByText('25 Nov 2026')).not.toBeInTheDocument();
  expect(display.getByText('Scheduled')).toBeVisible();
  if (view === 'card') {
    expect(display.getByText('Original target date')).toBeVisible();
    expect(display.getByText('LMS booked meeting')).toBeVisible();
    expect(display.getByText('Scheduled in Aptem')).toBeVisible();
    expect(display.getByText('25 November 2026')).toBeVisible();
    expect(display.getByText('No LMS booking recorded')).toBeVisible();
  }
  expect(display.getByText('8 December 2026')).toBeVisible();
  expect(display.getByText('12:00 · Europe/London')).toBeVisible();
  expect(display.queryByText(/meeting time has not been booked/)).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Join meeting' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Reschedule meeting' })).not.toBeInTheDocument();
  fireEvent.click(display.getByRole('button', { name: 'Book a time' }));
  expect(onSchedule).toHaveBeenCalledExactlyOnceWith(row);
  expect(row).toEqual(before);
});

it('shows the separate LMS appointment for an imported review', () => {
  const row: LearnerCalendarEvent = { ...review, id: 'imported-review:42', eventKey: 'imported-review:42',
    source: 'progress-review', reviewSource: 'aptem', status: 'scheduled',
    date: '2027-01-14', targetDate: '2027-01-12', scheduledDate: '2027-01-14', scheduledTime: '15:00',
    calendarEventKey: 'review:42', bookingStatus: 'scheduled', syncState: 'synced',
    importedReview: { id: '42', aptemReviewId: '42', name: 'Progress Review 2', type: 'Progress Review',
      reviewerName: 'Synthetic Coach', plannedDate: '2027-01-12', plannedTime: '14:00', targetDate: '2026-11-25', completedDate: null,
      status: 'scheduled', extractionStatus: 'partial', detailsAvailable: false, sections: [] } };
  render(<MemoryRouter><ReviewsHome sessions={[row]} attendance={[]}
    learner={{ kind: 'apprenticeship', id: '11' }} today="2026-12-09" timeZone="Europe/London"
    loading={false} error="" busy={false} canAct titleOf={event => event.title}
    onSchedule={vi.fn()} onAttend={vi.fn()} onReport={vi.fn()} /></MemoryRouter>);
  const card = within(screen.getByRole('article', { name: 'Current review' }));
  const timeline = within(screen.getByRole('region', { name: 'Scroll through progress review meetings' }));
  expect(timeline.getByText('14 Jan 2027')).toBeVisible();
  expect(timeline.queryByText('25 Nov 2026')).not.toBeInTheDocument();
  expect(card.getByText('25 November 2026')).toBeVisible();
  expect(card.getByText('12 January 2027')).toBeVisible();
  expect(card.getByText('14 January 2027')).toBeVisible();
  expect(card.getByText('14:00 · Europe/London')).toBeVisible();
  expect(card.getByText('15:00 · Europe/London · 60 minutes')).toBeVisible();
  expect(card.queryByText('No LMS booking recorded')).not.toBeInTheDocument();
});
