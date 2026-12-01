import { cleanup, render, screen } from '@testing-library/react';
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
