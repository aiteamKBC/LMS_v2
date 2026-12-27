import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { EmployerLearnerCard } from '@/api/employerPortal';
import type { EmployerTeamsMeeting } from '@/api/employerMeetings';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
import { EmployerMeetings } from './EmployerMeetings';

const api = vi.hoisted(() => ({ invitations: vi.fn() }));
vi.mock('@/api/employerMeetings', () => ({ fetchEmployerTeamsMeetings: api.invitations }));

const learner: EmployerLearnerCard = { id: '11', kind: 'apprenticeship', name: 'Alex Learner', email: 'alex@example.test',
  programme: 'Test programme', cohort: '', programmeStatus: 'Active', onboardingStatus: '', isActive: true,
  outstandingCount: 0, documentsTotal: 0, otjhProgress: null };
const planned: LearnerCalendarEvent = { id: 'imported-review:44', eventKey: 'imported-review:44', title: 'Progress Review 3',
  source: 'progress-review', importedReviewType: 'Progress Review', type: 'review', sequence: 3, status: 'not-scheduled',
  date: '2027-02-14', targetDate: '2027-02-14', scheduledDate: null, scheduledTime: null,
  durationMinutes: 60, coachName: 'Test Coach', coachEmail: 'coach@example.test', meetingProvider: '', meetingLink: '', notes: '',
  reviewSource: 'aptem', importedReview: { id: '44', aptemReviewId: 'source-44', name: 'Progress Review 3',
    type: 'Progress Review', reviewerName: 'Test Coach', plannedDate: '2027-02-14', plannedTime: null,
    status: 'planned', completedDate: null, extractionStatus: 'ready', detailsAvailable: true, sections: [] } };
const invitation: EmployerTeamsMeeting = { id: 'teams-3', title: 'Alex Learner - Progress Review 3',
  startsAt: '2027-02-15T13:30:00Z', endsAt: '2027-02-15T14:30:00Z',
  scheduledDate: '2027-02-15', scheduledTime: '13:30', endTime: '14:30',
  joinUrl: 'https://teams.example.test/review-3', coachName: 'Test Coach',
  learners: [{ id: learner.id, kind: learner.kind, name: learner.name }] };
const booked: LearnerCalendarEvent = { ...planned, calendarEventKey: 'booked-44', status: 'scheduled',
  scheduledDate: invitation.scheduledDate, scheduledTime: `${invitation.scheduledTime}:00`,
  meetingLink: 'https://teams.example.test/lms-review-3', invited: true, syncState: 'synced' };

beforeEach(() => {
  vi.resetAllMocks();
  api.invitations.mockResolvedValue({ status: 'ready', meetings: [invitation] });
});
afterEach(cleanup);

function show(events = [planned], owner = learner) {
  return render(<MemoryRouter><EmployerMeetings employerId="8" learners={[owner]}
    reviews={{ [`${owner.kind}:${owner.id}`]: { status: 'ready', data: events } }} today="2026-12-01" /></MemoryRouter>);
}

async function panel(count: number) {
  const region = await screen.findByRole('region', { name: `Meetings to attend (${count})` });
  expect(within(region).queryByRole('status', { name: 'Checking Teams invitations' })).not.toBeInTheDocument();
  return within(region);
}

describe('employer planned reviews and Teams invitations', () => {
  it.each(['apprenticeship', 'commercial'] as const)('shows only the next due %s review after recorded attendance, including overdue plans', async kind => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [] });
    show([
      { ...planned, id: 'later', eventKey: 'later', title: 'Later review', targetDate: '2027-02-14' },
      { ...planned, id: 'old', eventKey: 'old', title: 'Earlier outstanding review', targetDate: '2026-04-01' },
      { ...planned, id: 'attended', eventKey: 'attended', title: 'Attended review', targetDate: '2026-07-01', reviewAttendance: 'attended' },
      { ...planned, id: 'next', eventKey: 'next', title: 'Next overdue review', targetDate: '2026-10-01' },
    ], { ...learner, kind });
    const meetings = await panel(1);
    expect(meetings.getAllByRole('article')).toHaveLength(1);
    expect(meetings.getByRole('link', { name: 'Next overdue review' })).toHaveAttribute('href',
      `/employers/8/learner/${kind}/11?tab=reviews&reviewId=next`);
    expect(meetings.getByText('Planned date: 1 Oct 2026 · Time to be confirmed')).toBeVisible();
    expect(meetings.queryByText(/Later review|Earlier outstanding review|Attended review/)).not.toBeInTheDocument();
  });

  it('selects the earliest future appointment ahead of overdue plans and stale bookings', async () => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [] });
    const booked: LearnerCalendarEvent = { ...planned, importedReview: undefined, status: 'scheduled', scheduledTime: '10:00',
      meetingLink: 'https://teams.example.test/next', invited: true, syncState: 'synced' };
    show([
      { ...planned, title: 'Overdue plan', targetDate: '2026-07-01' },
      { ...booked, id: 'stale', eventKey: 'stale', title: 'Stale booking', scheduledDate: '2026-11-01' },
      { ...booked, id: 'later', eventKey: 'later', title: 'Later booking', scheduledDate: '2026-12-12' },
      { ...booked, id: 'next', eventKey: 'next', title: 'Next booking', scheduledDate: '2026-12-10' },
    ]);
    const meetings = await panel(1);
    expect(meetings.getAllByRole('article')).toHaveLength(1);
    expect(meetings.getByRole('link', { name: 'Join Alex Learner: Next booking' })).toBeVisible();
    expect(meetings.queryByText(/Overdue plan|Stale booking|Later booking/)).not.toBeInTheDocument();
  });

  it('keeps learners with the same id and different kinds separate', async () => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [] });
    render(<MemoryRouter><EmployerMeetings employerId="8" learners={[learner, { ...learner, kind: 'commercial', name: 'Morgan Learner' }]}
      reviews={{
        'apprenticeship:11': { status: 'ready', data: [planned, { ...planned, eventKey: 'later', targetDate: '2027-05-14' }] },
        'commercial:11': { status: 'ready', data: [{ ...planned, eventKey: 'commercial-review' }] },
      }} today="2026-12-01" /></MemoryRouter>);
    const meetings = await panel(2);
    expect(meetings.getAllByRole('article')).toHaveLength(2);
    expect(meetings.getAllByRole('link', { name: 'View review' }).map(link => link.getAttribute('href'))).toEqual([
      '/employers/8/learner/apprenticeship/11?tab=reviews&reviewId=imported-review%3A44',
      '/employers/8/learner/commercial/11?tab=reviews&reviewId=commercial-review',
    ]);
  });

  it.each(['apprenticeship', 'commercial'] as const)('shows one %s review when its Teams date differs from its planned date', async kind => {
    const original = structuredClone(planned);
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [{ ...invitation, learners: [{ ...invitation.learners[0], kind }] }] });
    show([Object.freeze(original)], { ...learner, kind });
    const meetings = await panel(1);
    expect(meetings.getAllByRole('article')).toHaveLength(1);
    expect(meetings.getByText('15 Feb 2027 · 13:30 – 14:30')).toBeVisible();
    expect(meetings.getByText('Teams invitation · Planned review date: 14 Feb 2027')).toBeVisible();
    expect(meetings.getByRole('link', { name: 'Join Alex Learner: Progress Review 3' }))
      .toHaveAttribute('href', invitation.joinUrl);
    expect(meetings.getByRole('link', { name: 'View review' })).toHaveAttribute('href',
      `/employers/8/learner/${kind}/11?tab=reviews&reviewId=imported-review%3A44`);
    expect(meetings.queryByText('Awaiting booking with the coach.')).not.toBeInTheDocument();
    expect(meetings.queryByRole('button', { name: /^Book time/ })).not.toBeInTheDocument();
    expect(original).toEqual(planned);
  });

  it('uses an explicit occurrence number for a native review and tolerates subject spacing and punctuation', async () => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [{ ...invitation, title: '  ALEX LEARNER — Progress Review #3  ' }] });
    show([{ ...planned, importedReview: undefined, reviewSource: 'curriculum', title: 'Progress Review', occurrenceNumber: 3 }]);
    expect((await panel(1)).getByRole('link', { name: 'Join Alex Learner: Progress Review' })).toBeVisible();
  });

  it.each([
    ['another learner', { learners: [{ ...invitation.learners[0], id: '12' }] }],
    ['another learner kind', { learners: [{ ...invitation.learners[0], kind: 'commercial' as const }] }],
    ['another numbered review', { title: 'Alex Learner - Progress Review 4' }],
    ['an unnumbered review', { title: 'Alex Learner - Progress Review' }],
    ['another kind of meeting', { title: 'Alex Learner - Progress Review 3 preparation' }],
    ['a group invitation', { learners: [...invitation.learners, { ...invitation.learners[0], id: '12', name: 'Morgan Learner' }] }],
  ] satisfies [string, Partial<EmployerTeamsMeeting>][])('keeps %s independently visible', async (_label, change) => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [{ ...invitation, ...change }] });
    show();
    const meetings = await panel(2);
    expect(meetings.getAllByRole('article')).toHaveLength(2);
    expect(meetings.getByText('Awaiting booking with the coach.')).toBeVisible();
    expect(meetings.getByRole('link', { name: /^Join Teams:/ })).toHaveAttribute('href', invitation.joinUrl);
  });

  it('keeps two external appointments with the same numbered subject instead of choosing one', async () => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [invitation,
      { ...invitation, id: 'teams-3-second', scheduledDate: '2027-02-22', joinUrl: 'https://teams.example.test/second' }] });
    show();
    const meetings = await panel(3);
    expect(meetings.getAllByRole('article')).toHaveLength(3);
    expect(meetings.getAllByRole('link', { name: /^Join Teams:/ })).toHaveLength(2);
  });

  it('keeps an ambiguous review title visible when two review records share that number', async () => {
    show([planned, { ...planned, id: 'second-review', eventKey: 'second-review' }]);
    const meetings = await panel(2);
    expect(meetings.getAllByRole('article')).toHaveLength(2);
    expect(meetings.getByRole('link', { name: /^Join Teams:/ })).toBeVisible();
  });

  it('does not substitute an invitation by title for a reserved local booking', async () => {
    show([{ ...planned, bookingReserved: true }]);
    expect((await panel(2)).getAllByRole('article')).toHaveLength(2);
  });

  it('still shows a confirmed LMS appointment once when its invitation has the same learner, link and time', async () => {
    show([{ ...planned, importedReview: undefined, calendarEventKey: 'booked-44', status: 'scheduled',
      scheduledDate: invitation.scheduledDate, scheduledTime: invitation.scheduledTime,
      meetingLink: invitation.joinUrl, invited: true, syncState: 'synced' }]);
    const meetings = await panel(1);
    expect(meetings.getAllByRole('article')).toHaveLength(1);
    expect(meetings.getByRole('link', { name: 'Join Alex Learner: Progress Review 3' })).toBeVisible();
  });

  it.each(['apprenticeship', 'commercial'] as const)('shows a booked %s review once when its matching invitation has a different link', async kind => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [{ ...invitation, learners: [{ ...invitation.learners[0], kind }] }] });
    const original = structuredClone(booked);
    show([Object.freeze(original)], { ...learner, kind });
    const meetings = await panel(1);
    expect(meetings.getAllByRole('article')).toHaveLength(1);
    expect(meetings.getByRole('link', { name: 'Join Alex Learner: Progress Review 3' }))
      .toHaveAttribute('href', booked.meetingLink);
    expect(meetings.getByRole('link', { name: 'View review' })).toHaveAttribute('href',
      `/employers/8/learner/${kind}/11?tab=reviews&reviewId=imported-review%3A44`);
    expect(meetings.queryByRole('link', { name: /^Join Teams:/ })).not.toBeInTheDocument();
    expect(meetings.queryByRole('button', { name: /^Book time/ })).not.toBeInTheDocument();
    expect(original).toEqual(booked);
  });

  it.each([
    ['another learner', { learners: [{ ...invitation.learners[0], id: '12' }] }],
    ['another learner kind', { learners: [{ ...invitation.learners[0], kind: 'commercial' as const }] }],
    ['another review number', { title: 'Alex Learner - Progress Review 4' }],
    ['another date', { scheduledDate: '2027-02-16' }],
    ['another time', { scheduledTime: '14:30' }],
    ['another duration', { endsAt: '2027-02-15T15:00:00Z' }],
    ['a group invitation', { learners: [...invitation.learners, { ...invitation.learners[0], id: '12', name: 'Morgan Learner' }] }],
  ] satisfies [string, Partial<EmployerTeamsMeeting>][])('keeps a booked review separate from %s', async (_label, change) => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [{ ...invitation, ...change }] });
    show([booked]);
    const meetings = await panel(2);
    expect(meetings.getAllByRole('article')).toHaveLength(2);
    expect(meetings.getByRole('link', { name: /^Join Teams:/ })).toBeVisible();
  });

  it('keeps conflicting invitations visible when both match a booked review', async () => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [invitation,
      { ...invitation, id: 'other-invitation', joinUrl: 'https://teams.example.test/other' }] });
    show([booked]);
    expect((await panel(3)).getAllByRole('article')).toHaveLength(3);
  });

  it.each([
    { invited: false, syncState: 'pending' },
    { bookingReserved: true },
    { meetingLink: '' },
    { meetingLink: 'invalid-link' },
  ] satisfies Partial<LearnerCalendarEvent>[])('keeps the Teams invitation available when the local booking cannot supply a confirmed join action: %j', async change => {
    show([{ ...booked, ...change }]);
    expect((await panel(2)).getByRole('link', { name: /^Join Teams:/ })).toBeVisible();
  });

  it('does not hide another learner invitation that reuses the same Teams link and time', async () => {
    api.invitations.mockResolvedValue({ status: 'ready', meetings: [{ ...invitation,
      learners: [{ id: '12', kind: 'commercial', name: 'Morgan Learner' }] }] });
    show([{ ...planned, importedReview: undefined, calendarEventKey: 'booked-44', status: 'scheduled',
      scheduledDate: invitation.scheduledDate, scheduledTime: invitation.scheduledTime,
      meetingLink: invitation.joinUrl, invited: true, syncState: 'synced' }]);
    expect((await panel(2)).getAllByRole('article')).toHaveLength(2);
  });

  it('retains the planned review during an invitation outage and combines it after a successful retry', async () => {
    api.invitations.mockRejectedValueOnce(new Error('Calendar unavailable'));
    show();
    expect(await screen.findByRole('alert')).toHaveTextContent('Some Teams invitations could not be checked.');
    expect(screen.getByRole('button', { name: /^Book time/ })).toBeVisible();
    expect(screen.getByText('Planned date: 14 Feb 2027 · Time to be confirmed')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Retry Teams invitations' }));
    const meetings = await panel(1);
    expect(meetings.getByRole('link', { name: 'Join Alex Learner: Progress Review 3' })).toBeVisible();
    expect(meetings.getAllByRole('article')).toHaveLength(1);
  });
});
