import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import type { ReviewInbox, ReviewSession } from '@/features/coach/attendance/api/unmatchedAttendance';
import { UnmatchedAttendanceContent } from './page';

const mocks = vi.hoisted(() => ({ read: vi.fn(), link: vi.fn(), invalidate: vi.fn() }));
vi.mock('@/features/coach/attendance/api/unmatchedAttendance', () => ({ readUnmatchedAttendance: mocks.read, linkUnmatchedParticipant: mocks.link }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: () => null }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({}) }));
vi.mock('@/api/learnerRead', () => ({ invalidateLearnerReads: vi.fn() }));
vi.mock('@/api/cachedRequest', () => ({ invalidateCachedResource: mocks.invalidate }));

const session: ReviewSession = { id: 'O1', seriesId: 'S1', sessionNumber: 1, moduleId: 'M1', title: 'Example lecture',
  startsAt: '2026-12-01T10:00:00Z', reportReady: true,
  participants: [{ name: 'Guest learner', email: 'guest@example.test', seconds: 3600, sourceRecordIds: ['R1'] }],
  candidates: [{ learnerProfileId: 1, name: 'Assigned learner', email: 'learner@example.test' }] };
function mount(identity = 'coach@example.test', entry = '/coach/attendance/unmatched') {
  return render(<MemoryRouter initialEntries={[entry]}><UnmatchedAttendanceContent enabled identity={identity} /></MemoryRouter>);
}
beforeEach(() => { vi.resetAllMocks(); mocks.read.mockResolvedValue({ sessions: [session], summary: { participants: 1, sessions: 1 }, readOnly: false }); });
afterEach(cleanup);

describe('Coach unmatched review', () => {
  it('loads the email deep link and requires an explicit learner choice', async () => {
    mount(undefined, '/coach/attendance/unmatched?seriesId=S1&sessionNumber=1&moduleId=M1');
    const select = await screen.findByRole('combobox');
    expect(mocks.read).toHaveBeenCalledWith('seriesId=S1&sessionNumber=1&moduleId=M1');
    expect(select).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Link identity' })).toBeDisabled();
    expect(screen.getAllByRole('option')).toHaveLength(2);
  });
  it('blocks a duplicate click, refreshes saved evidence, and invalidates attendance reads', async () => {
    let finish!: (value: unknown) => void;
    mocks.link.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    mount();
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: '1' } });
    const button = screen.getByRole('button', { name: 'Link identity' });
    fireEvent.click(button); fireEvent.click(button);
    expect(mocks.link).toHaveBeenCalledTimes(1);
    expect(mocks.link).toHaveBeenCalledWith(session, session.participants[0], 1);
    mocks.read.mockResolvedValue({ session: { ...session, participants: [] }, readOnly: false });
    await act(async () => finish({ learnerName: 'Assigned learner', scope: 'module', recalculation: 'complete' }));
    expect(await screen.findByText('No identities belonging to your learners need review in this session.')).toBeInTheDocument();
    expect(screen.getAllByText('0')).toHaveLength(2);
    expect(mocks.invalidate).toHaveBeenCalledWith('coach-attendance-detail');
    expect(mocks.invalidate).toHaveBeenCalledWith('coach-attendance-context');
  });
  it('keeps the selection on a conflict and shows the server error', async () => {
    mocks.link.mockRejectedValue(new Error('Already linked by another coach. Refresh the session.'));
    mount();
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Link identity' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Already linked');
    expect(screen.getByRole('combobox')).toHaveValue('1');
    expect(mocks.invalidate).not.toHaveBeenCalled();
  });
  it('disables linking for read-only view-as and unfinished reports', async () => {
    mocks.read.mockResolvedValue({ sessions: [{ ...session, reportReady: false }], readOnly: true });
    mount();
    expect(await screen.findByRole('combobox')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Link identity' })).toBeDisabled();
    expect(screen.getByText(/read-only mode/)).toBeInTheDocument();
  });
  it('offers retry after a failed read', async () => {
    mocks.read.mockRejectedValueOnce(new Error('Service unavailable'));
    mount();
    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('combobox')).toBeInTheDocument();
  });
  it('does not expose a late response after the coach identity changes', async () => {
    let oldResponse!: (value: ReviewInbox) => void;
    mocks.read.mockImplementationOnce(() => new Promise(resolve => { oldResponse = resolve; }))
      .mockResolvedValueOnce({ sessions: [], readOnly: false });
    const view = mount();
    view.rerender(<MemoryRouter><UnmatchedAttendanceContent enabled identity="next@example.test" /></MemoryRouter>);
    await waitFor(() => expect(screen.getByText('No attendance identities need your review')).toBeInTheDocument());
    await act(async () => oldResponse({ sessions: [session], readOnly: false }));
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  });
});
