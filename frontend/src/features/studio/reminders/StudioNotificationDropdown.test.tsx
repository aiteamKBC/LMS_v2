import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { StudioReminderContext, type ReminderContext } from './context';
import { StudioReminderBell } from './StudioReminderSummary';
import { studioReminders } from './model';
import { identity, now, calendar, lectures, monthly, week } from './fixtures';

afterEach(cleanup);
function Location() { return <output aria-label="Current route">{useLocation().pathname}</output>; }
function view(changes: Partial<ReminderContext> = {}) {
  const value: ReminderContext = { items: studioReminders({ identity, now, calendar: calendar(), lectures: lectures(), monthly: monthly(), week: week() }), metrics: null, loading: false, errors: [], refresh: vi.fn(), requestLoad: vi.fn(), preview: false, basePath: '/studio', unread: 6, markRead: vi.fn(), ...changes };
  render(<MemoryRouter initialEntries={['/studio']}><StudioReminderContext.Provider value={value}><StudioReminderBell /><button>Outside</button><Location /></StudioReminderContext.Provider></MemoryRouter>);
  return { value, trigger: screen.getByRole('button', { name: /Notifications/ }) };
}
it('opens without navigating or marking read and reuses canonical rows, date/time and links', () => {
  const { value, trigger } = view(); expect(value.requestLoad).not.toHaveBeenCalled(); fireEvent.click(trigger);
  const panel = screen.getByRole('dialog', { name: 'Notifications' });
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/studio');
  expect(value.requestLoad).toHaveBeenCalledOnce(); expect(value.markRead).not.toHaveBeenCalled();
  expect(within(panel).getByRole('heading', { name: 'Campaign workshop' })).toBeVisible();
  expect(within(panel).getByText(/8 Dec.*10:00.*UK time/)).toBeVisible();
  expect(within(panel).getByRole('link', { name: 'View OTJH progress' })).toHaveAttribute('href', '/studio/learning-record?view=hours');
  fireEvent.click(within(panel).getByRole('button', { name: 'Mark reminders as read' })); expect(value.markRead).toHaveBeenCalledOnce();
  fireEvent.click(within(panel).getByRole('link', { name: 'View all reminders' }));
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/studio/reminders'); expect(screen.queryByRole('dialog')).toBeNull();
});
it('supports toggle, close, outside pointer and keyboard focus restoration', async () => {
  const user = userEvent.setup(); const { trigger } = view();
  trigger.focus(); await user.keyboard('{Enter}'); expect(screen.getByRole('dialog')).toHaveFocus();
  await user.keyboard('{Escape}'); expect(trigger).toHaveFocus(); expect(screen.queryByRole('dialog')).toBeNull();
  await user.click(trigger); await user.click(trigger); expect(screen.queryByRole('dialog')).toBeNull();
  await user.click(trigger); await user.click(screen.getByRole('button', { name: 'Close Notifications' })); expect(trigger).toHaveFocus();
  await user.click(trigger); fireEvent.pointerDown(screen.getByRole('button', { name: 'Outside' })); expect(screen.queryByRole('dialog')).toBeNull();
  await user.click(trigger); fireEvent.keyDown(document, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull(); expect(trigger).toHaveFocus();
});
it('distinguishes loading, empty and failed data and allows retry', () => {
  let current = view({ items: [], loading: true }); fireEvent.click(current.trigger);
  expect(within(screen.getByRole('dialog')).getByRole('status')).toHaveTextContent('Loading your notifications');
  expect(screen.queryByText('No notifications to show.')).toBeNull(); cleanup();
  current = view({ items: [] }); fireEvent.click(current.trigger); expect(screen.getByText('No notifications to show.')).toBeVisible(); cleanup();
  current = view({ items: [], errors: ['Learning sessions could not be loaded.'] }); fireEvent.click(current.trigger);
  expect(screen.getByRole('alert')).toHaveTextContent('Learning sessions could not be loaded.');
  expect(screen.getByText('Notifications are unavailable right now.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' })); expect(current.value.refresh).toHaveBeenCalledOnce();
});
it('preserves loaded notifications during a partial failure and prevents staff actions', () => {
  const { trigger, value } = view({ errors: ['Programme OTJH could not be loaded.'], preview: true, basePath: '/studio/commercial/125' });
  fireEvent.click(trigger); expect(screen.getByRole('alert')).toBeVisible();
  expect(screen.getByRole('heading', { name: 'Campaign workshop' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Mark reminders as read' })).toBeNull();
  expect(screen.queryByRole('link', { name: 'View OTJH progress' })).toBeNull();
  expect(screen.getByRole('link', { name: 'View all reminders' })).toHaveAttribute('href', '/studio/commercial/125/reminders');
  expect(value.markRead).not.toHaveBeenCalled();
});
