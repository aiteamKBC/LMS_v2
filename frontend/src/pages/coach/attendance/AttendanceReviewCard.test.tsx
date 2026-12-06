import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AttendanceReviewCard } from './AttendanceReviewCard';
const read = vi.hoisted(() => vi.fn());
vi.mock('@/features/coach/attendance/api/unmatchedAttendance', () => ({ readUnmatchedAttendance: read }));
beforeEach(() => vi.resetAllMocks());
afterEach(cleanup);
const card = (identity = 'coach') => <MemoryRouter><AttendanceReviewCard enabled identity={identity} /></MemoryRouter>;
it('uses the full server count and links to the review inbox', async () => {
  read.mockResolvedValue({ summary: { participants: 12, sessions: 3 } });
  render(card());
  expect(await screen.findByText('12 to review')).toBeInTheDocument();
  expect(screen.getByText('12 unmatched identities across 3 sessions')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: /Review attendance/ })).toHaveAttribute('href', '/coach/attendance/unmatched');
  expect(read).toHaveBeenCalledWith('summary=1');
});
it('distinguishes loading and failure from a verified zero', async () => {
  read.mockRejectedValueOnce(new Error('unavailable')).mockResolvedValueOnce({ summary: { participants: 0, sessions: 0 } });
  render(card());
  expect(screen.getByText('Checking attendance reviews…')).toBeInTheDocument();
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Up to date')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: /View reviews/ })).toBeInTheDocument();
});
it('never displays a previous coach count after identity changes', async () => {
  let resolve!: (value: unknown) => void;
  read.mockImplementationOnce(() => new Promise(done => { resolve = done; })).mockResolvedValueOnce({ summary: { participants: 0, sessions: 0 } });
  const view = render(card()); view.rerender(card('second-coach'));
  expect(await screen.findByText('Up to date')).toBeInTheDocument();
  await act(async () => resolve({ summary: { participants: 99, sessions: 9 } }));
  expect(screen.queryByText('99 to review')).not.toBeInTheDocument();
});
