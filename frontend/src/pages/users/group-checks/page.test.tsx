import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { mayAccessRoute } from '@/lib/routeAccess';
import GroupChecksPage from './page';

vi.mock('../presentation/EnrolmentPage', () => ({ EnrolmentPage: ({ children }: { children: React.ReactNode }) => <main>{children}</main> }));
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn() }));
vi.mock('@/hooks/useToast', () => ({ useToast: () => toast }));

const check = {
  learnerId: 7, learnerName: 'Learner Seven', learnerEmail: 'seven@example.test', source: 'commercial',
  programme: 'P', cohort: 'C', group: 'New', currentGroup: 'Old', reason: 'unknown',
};
const reply = (body: unknown, ok = true) => ({ ok, status: ok ? 200 : 502, json: async () => body });
const fetchMock = vi.fn();
const show = () => render(<MemoryRouter><GroupChecksPage /></MemoryRouter>);

beforeEach(() => { vi.clearAllMocks(); fetchMock.mockReset(); vi.stubGlobal('fetch', fetchMock); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('lists the learner, says where they still are, and removes them once matched', async () => {
  fetchMock.mockResolvedValueOnce(reply({ count: 1, results: [check] }));
  show();
  expect((await screen.findByRole('link', { name: 'Learner Seven' })).getAttribute('href')).toBe('/users/7?source=commercial');
  expect(screen.getByText(/“New” is missing or inactive/)).toBeTruthy();
  expect(screen.getByText('Assigned group: “Old”.')).toBeTruthy();

  fetchMock.mockResolvedValueOnce(reply({ check }));
  fireEvent.click(screen.getByRole('button', { name: /again/ }));
  await waitFor(() => expect(toast.warning).toHaveBeenCalled());
  expect(screen.getByRole('link', { name: 'Learner Seven' })).toBeTruthy();

  fetchMock.mockResolvedValueOnce(reply({ check: null }));
  fireEvent.click(screen.getByRole('button', { name: /again/ }));
  await waitFor(() => expect(screen.queryByRole('link', { name: 'Learner Seven' })).toBeNull());
  expect(fetchMock.mock.lastCall?.[0]).toBe('/learner_api/group-checks/7/retry/');
  expect(toast.success).toHaveBeenCalled();
});

it('shows a load failure instead of an all-clear', async () => {
  fetchMock.mockResolvedValueOnce(reply({ error: 'Group checks could not be loaded.' }, false));
  show();
  expect(await screen.findByText('Group checks could not be loaded.')).toBeTruthy();
  expect(screen.queryByText(/is matched/)).toBeNull();
});

it('is for enrolment staff only', () => {
  const allowed = (role: string, access: string | null) =>
    mayAccessRoute('/users/group-checks', { role, access } as Parameters<typeof mayAccessRoute>[1]);
  expect(allowed('staff', 'enrolment')).toBe(true);
  expect(allowed('staff', 'coach')).toBe(false);
  expect(allowed('learner', null)).toBe(false);
});
