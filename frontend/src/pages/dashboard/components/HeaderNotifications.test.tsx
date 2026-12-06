import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { ThemeProvider } from '@/hooks/useTheme';
import { Header } from '@/components/feature/Header';

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({
  auth: { user: { fullName: 'Sample Account' }, account: { id: 1, role: 'staff' }, roles: [] },
  logout: vi.fn(),
}) }));
vi.mock('@/components/feature/WorkspaceSwitcher', () => ({ WorkspaceSwitcher: () => null }));
vi.mock('@/features/old-otjh/PreviousRecordMenuItem', () => ({ PreviousRecordMenuItem: () => null }));

afterEach(cleanup);

it.each([
  { notificationsLoading: false, notificationsError: '', message: 'No notifications to show.', role: 'status' },
  { notificationsLoading: true, notificationsError: '', message: 'Loading notifications...', role: 'status' },
  { notificationsLoading: false, notificationsError: 'Could not load quality alerts.', message: 'Could not load quality alerts.', role: 'alert' },
])('keeps the quality bell available for $message', ({ message, role, ...state }) => {
  render(<MemoryRouter><ThemeProvider><Header pageTitle="Quality" onOpenSearch={() => {}} sidebarSignOut notifications={[]} {...state} /></ThemeProvider></MemoryRouter>);
  const trigger = screen.getByRole('button', { name: 'Notifications' });
  expect(trigger).toBeVisible();
  expect(trigger.textContent).toBe('');
  fireEvent.click(trigger);
  expect(screen.getByRole(role)).toHaveTextContent(message);
  if (state.notificationsLoading || state.notificationsError) {
    expect(screen.queryByText('0 red feedbacks')).not.toBeInTheDocument();
  }
});

it('preserves the notification count, selection and Escape handling', () => {
  const onNotificationClick = vi.fn();
  const notifications = Array.from({ length: 12 }, (_, index) => ({
    id: String(index), title: `Sample alert ${index}`, description: 'Synthetic feedback',
  }));
  render(<MemoryRouter><ThemeProvider><Header pageTitle="Quality" onOpenSearch={() => {}} sidebarSignOut notifications={notifications} onNotificationClick={onNotificationClick} /></ThemeProvider></MemoryRouter>);
  const trigger = screen.getByRole('button', { name: 'Notifications (12)' });
  expect(trigger).toHaveTextContent('9+');
  fireEvent.click(trigger);
  fireEvent.keyDown(document, { key: 'Escape' });
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole('menuitem', { name: /Sample alert 0/ }));
  expect(onNotificationClick).toHaveBeenCalledWith(notifications[0]);
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
});

it('does not add a notification control to workspaces without a notification source', () => {
  render(<MemoryRouter><ThemeProvider><Header pageTitle="Sample workspace" onOpenSearch={() => {}} sidebarSignOut /></ThemeProvider></MemoryRouter>);
  expect(screen.queryByRole('button', { name: /Notifications/ })).not.toBeInTheDocument();
});
