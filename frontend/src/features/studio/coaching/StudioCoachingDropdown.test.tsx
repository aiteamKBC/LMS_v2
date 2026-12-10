import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
import { StudioCoachingContext, type StudioCoachingContextValue } from './context';
import { studioMeetings, meetingKinds } from './model';
import { calendar, meeting } from '../reminders/fixtures';
import { StudioReminderContext } from '../reminders/context';
import { StudioHeader } from '../shell/StudioHeader';

afterEach(cleanup);
function Location() { return <output aria-label="Current route">{useLocation().pathname}</output>; }
function view(changes: Partial<LearnerCalendarEvent> = {}, overrides: Partial<StudioCoachingContextValue> = {}) {
  const source = { ...calendar(), events: meetingKinds.map(kind => meeting({ source: kind, id: kind, eventKey: kind, coachEmail: 'coach@example.test', status: 'not-scheduled', scheduledDate: null, scheduledTime: null, ...changes })) };
  const value: StudioCoachingContextValue = { ...studioMeetings(source, Date.parse('2026-12-08T11:30:00Z')), calendar: source, loading: false, errors: [], preview: false, basePath: '/studio', requestLoad: vi.fn(), refresh: vi.fn(), open: vi.fn(), ...overrides };
  const reminders = { items: [], metrics: null, loading: false, errors: [], refresh: vi.fn(), requestLoad: vi.fn(), preview: false, basePath: '/studio', unread: 2, markRead: vi.fn() };
  render(<MemoryRouter initialEntries={['/studio/assignments']}><StudioCoachingContext.Provider value={value}><StudioReminderContext.Provider value={reminders}>
    <StudioHeader pageLabel="Assignments" displayName="Test Learner" onOpenNavigation={vi.fn()} onLogout={vi.fn()} /><button>Outside control</button><Location />
  </StudioReminderContext.Provider></StudioCoachingContext.Provider></MemoryRouter>);
  return { value, reminders, trigger: screen.getByRole('button', { name: 'Coaching & Reviews' }) };
}

it('opens without navigating and supports trigger toggle, close button and outside pointer', () => {
  const { trigger, value } = view();
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(trigger);
  expect(screen.getByRole('dialog', { name: 'Coaching & Reviews' })).toBeVisible();
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/studio/assignments');
  expect(value.requestLoad).toHaveBeenCalledOnce();
  fireEvent.click(trigger);
  expect(screen.queryByRole('dialog')).toBeNull();
  fireEvent.click(trigger); fireEvent.click(screen.getByRole('button', { name: 'Close Coaching & Reviews' }));
  expect(trigger).toHaveFocus(); expect(screen.queryByRole('dialog')).toBeNull();
  fireEvent.click(trigger); fireEvent.pointerDown(screen.getByRole('button', { name: 'Outside control' }));
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('supports Enter, Escape with focus restoration, and tabbing outside', async () => {
  const user = userEvent.setup(); const { trigger } = view();
  trigger.focus(); await user.keyboard('{Enter}');
  expect(screen.getByRole('dialog')).toHaveFocus();
  await user.keyboard('{Escape}'); expect(trigger).toHaveFocus(); expect(screen.queryByRole('dialog')).toBeNull();
  await user.keyboard(' '); await user.tab();
  expect(screen.getByRole('button', { name: 'Close Coaching & Reviews' })).toHaveFocus();
  await user.tab(); await user.tab(); await user.tab();
  expect(screen.getByRole('button', { name: /Notifications/ })).toHaveFocus();
  expect(screen.queryByRole('dialog')).toBeNull();
});

it.each(meetingKinds)('uses canonical schedule and reschedule actions for %s', kind => {
  const { value, trigger } = view(); fireEvent.click(trigger);
  const region = screen.getByRole('region', { name: kind === 'mcr' ? 'Monthly Coaching Meeting (MCM)' : 'Progress Review (PR)' });
  fireEvent.click(within(region).getByRole('button', { name: 'Schedule' }));
  expect(value.open).toHaveBeenCalledWith(kind, true);
  expect(screen.queryByRole('dialog')).toBeNull(); expect(trigger).toHaveFocus();
  cleanup();
  const missed = view({ status: 'scheduled', scheduledDate: '2026-12-07', scheduledTime: '10:00', reviewAttendance: 'missed' });
  fireEvent.click(missed.trigger);
  fireEvent.click(within(screen.getByRole('region', { name: kind === 'mcr' ? 'Monthly Coaching Meeting (MCM)' : 'Progress Review (PR)' })).getByRole('button', { name: 'Reschedule' }));
  expect(missed.value.open).toHaveBeenCalledWith(kind, true);
});

it('shows confirmed date and UK time, and opens the existing booking details', () => {
  const { value, trigger } = view({ status: 'scheduled', scheduledDate: '2026-12-09', scheduledTime: '14:30' });
  fireEvent.click(trigger);
  expect(screen.getAllByText(/9 Dec.*14:30.*15:30.*UK time/)).toHaveLength(2);
  fireEvent.click(screen.getAllByRole('button', { name: 'View Booking' })[0]);
  expect(value.open).toHaveBeenCalledWith('mcr', false);
});

it('uses canonical join links and preserves completed records', () => {
  const { trigger } = view({ status: 'scheduled', scheduledDate: '2026-12-08', scheduledTime: '11:00' });
  fireEvent.click(trigger);
  expect(screen.getAllByRole('link', { name: 'Join Meeting' })).toHaveLength(2);
  expect(screen.getAllByRole('link', { name: 'Join Meeting' })[0]).toHaveAttribute('href', 'https://example.test/meeting');
  cleanup();
  const completed = view({ status: 'completed', scheduledDate: '2026-12-07', scheduledTime: '11:00' });
  fireEvent.click(completed.trigger);
  expect(screen.getAllByRole('button', { name: 'Completed' })).toHaveLength(2);
  expect(screen.queryByRole('button', { name: 'Schedule' })).toBeNull();
  fireEvent.click(screen.getAllByRole('button', { name: 'Completed' })[1]);
  expect(completed.value.open).toHaveBeenCalledWith('progress-review', false);
});

it('shows loading, unavailable, retry and empty states honestly', () => {
  let rendered = view({}, { current: {}, loading: true }); fireEvent.click(rendered.trigger);
  expect(within(screen.getByRole('dialog')).getAllByRole('status')).toHaveLength(2); cleanup();
  rendered = view({}, { current: {}, errors: ['Meeting service unavailable.'] }); fireEvent.click(rendered.trigger);
  expect(screen.getByRole('alert')).toHaveTextContent('Meeting service unavailable.');
  expect(screen.queryByRole('button', { name: 'Schedule' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' })); expect(rendered.value.refresh).toHaveBeenCalledOnce(); cleanup();
  rendered = view({}, { current: {} }); fireEvent.click(rendered.trigger);
  expect(screen.getAllByText('No assigned meeting in your current programme schedule.')).toHaveLength(2);
});

it('preserves preview restrictions and switches independently to notifications', () => {
  const { trigger, reminders } = view({}, { preview: true }); fireEvent.click(trigger);
  expect(screen.getAllByText('Read-only learner preview')).toHaveLength(2);
  expect(screen.queryByRole('button', { name: 'Schedule' })).toBeNull();
  expect(reminders.requestLoad).not.toHaveBeenCalled();
  const bell = screen.getByRole('button', { name: 'Notifications, 2 unread' });
  fireEvent.click(bell);
  expect(reminders.requestLoad).toHaveBeenCalledOnce();
  expect(screen.queryByRole('dialog', { name: 'Coaching & Reviews' })).toBeNull();
  expect(screen.getByRole('dialog', { name: 'Notifications' })).toBeVisible();
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/studio/assignments');
  fireEvent.click(screen.getByRole('link', { name: 'View all reminders' }));
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/studio/reminders');
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('closes the account menu before opening coaching', () => {
  const { trigger } = view(); fireEvent.click(screen.getByRole('button', { name: /Test Learner/ }));
  expect(screen.getByRole('menu', { name: 'Studio account' })).toBeVisible(); fireEvent.click(trigger);
  expect(screen.queryByRole('menu')).toBeNull(); expect(screen.getByRole('dialog')).toBeVisible();
});
