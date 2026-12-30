import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import MessageReportsPage from './page';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: React.ReactNode }) => <main>{children}</main> }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: {} }) }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock('@/hooks/useToast', () => ({ useToast: () => toast }));

const report = (id: number, extra = {}) => ({
  id, reason: 'bullying', note: 'Please look', reportedBy: 'Learner Two', createdAt: '2026-12-01T10:00:00Z',
  message: { body: `Text ${id}`, images: [], sender: 'Learner One', senderRole: 'learner', createdAt: '2026-12-01T09:00:00Z' },
  conversation: { kind: 'group', group: 'Group A' }, closedAt: null, closedBy: null, ...extra,
});
const reply = (body: unknown, status = 200) => ({ ok: status === 200, status, json: async () => body });
const fetchMock = vi.fn();

beforeEach(() => { vi.clearAllMocks(); fetchMock.mockReset(); vi.stubGlobal('fetch', fetchMock); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('shows reports, loads older ones, and closes one', async () => {
  fetchMock.mockResolvedValueOnce(reply({ reports: [report(9)], before: 9 }));
  render(<MessageReportsPage />);
  expect(await screen.findByText('Text 9')).toBeTruthy();
  expect(screen.getByText('Group chat: Group A')).toBeTruthy();

  fetchMock.mockResolvedValueOnce(reply({ reports: [report(3)], before: null }));
  fireEvent.click(screen.getByRole('button', { name: 'Load older reports' }));
  expect(await screen.findByText('Text 3')).toBeTruthy();
  expect(fetchMock.mock.lastCall?.[0]).toBe('/learner_api/messaging/reports/?status=open&before=9');

  fetchMock.mockResolvedValueOnce(reply({ error: 'Another reviewer must close it.' }, 403));
  await waitFor(() => expect(screen.getAllByRole('button', { name: /Close the report/ })[0]).toHaveProperty('disabled', false));
  fireEvent.click(screen.getAllByRole('button', { name: /Close the report/ })[0]);
  await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.anything(), 'Another reviewer must close it.'));
  expect(screen.getByText('Text 9')).toBeTruthy();

  fetchMock.mockResolvedValueOnce(reply(report(9, { closedAt: '2026-12-02T10:00:00Z', closedBy: 'Staff' })));
  fireEvent.click(screen.getAllByRole('button', { name: /Close the report/ })[0]);
  await waitFor(() => expect(screen.queryByText('Text 9')).toBeNull());
  expect(screen.getByText('Text 3')).toBeTruthy();
});

it('shows the pictures of a reported message', async () => {
  const message = { body: '', images: [{ id: 'p1', width: 40, height: 20 }], sender: 'Learner One', senderRole: 'learner', createdAt: '2026-12-01T09:00:00Z' };
  fetchMock.mockResolvedValueOnce(reply({ reports: [report(9, { message })], before: null }));
  render(<MessageReportsPage />);
  const open = await screen.findByRole('button', { name: 'Open picture from learner one' });
  expect(open.querySelector('img')?.getAttribute('src')).toBe('/learner_api/messaging/reports/9/images/p1/?size=small');
});

it('shows why access is refused, and who closed a report', async () => {
  fetchMock.mockResolvedValueOnce(reply({ error: 'You are not a reviewer of reported messages.' }, 403));
  render(<MessageReportsPage />);
  expect(await screen.findByText('You are not a reviewer of reported messages.')).toBeTruthy();

  fetchMock.mockResolvedValueOnce(reply({ reports: [report(1, { closedAt: '2026-12-02T10:00:00Z', closedBy: 'Reviewer' })], before: null }));
  fireEvent.click(screen.getByRole('button', { name: 'Closed' }));
  expect(await screen.findByText(/Closed by Reviewer/)).toBeTruthy();
  expect(screen.queryByRole('button', { name: /Close the report/ })).toBeNull();
});
