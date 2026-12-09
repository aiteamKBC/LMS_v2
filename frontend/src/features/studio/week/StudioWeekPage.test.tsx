import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import StudioWeekPage from './StudioWeekPage';

const mocks = vi.hoisted(() => ({ learning: {} as Record<string, unknown>, detail: {} as Record<string, unknown> }));
vi.mock('../home/useStudioHome', () => ({
  useStudioHome: () => mocks.learning,
}));

const week = (slot: number) => ({ id: `M1:${slot}`, moduleId: 'M1', weekId: `W${slot}`, weekNumber: slot, slotNumber: slot,
  kind: 'live-session', title: `Week ${slot}`, startDate: `2026-12-${String(slot).padStart(2, '0')}`, endDate: `2026-12-${String(slot + 6).padStart(2, '0')}`,
  status: slot === 2 ? 'current' : 'upcoming', progress: slot === 2 ? 50 : 0, completedActivities: slot === 2 ? 1 : 0, totalActivities: slot === 2 ? 2 : 0,
  attendance: 'unmarked', sessionState: 'unscheduled', holidayNote: '', holidays: [] });

function prepare(kind: 'commercial' | 'apprenticeship' = 'commercial') {
  const weeks = [week(1), week(2), week(3)];
  mocks.learning = {
    identity: { kind, id: '125' },
    summary: { real: { programme: 'Marketing Executive Level 4' }, loading: false, loadError: null, refresh: vi.fn() },
    weekly: { real: { modules: [{ id: 'M1', title: 'Social Media' }], weeks, selectedWeek: null }, loading: false, loadError: null, refresh: vi.fn() },
    points: { data: { weeks: { W2: { moduleId: 'M1', points: [{ id: 'P1', title: 'Channel choices', componentIds: ['READ', 'QUIZ'] }] } } }, error: '', refresh: vi.fn() },
  };
  mocks.detail = { data: { modules: [{ id: 'M1', title: 'Social Media' }], weeks, selectedWeek: {
    weekId: 'M1:2', introduction: 'Use this week to compare suitable channels.',
    learningOutcomes: ['Choose a channel using campaign evidence'],
    summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 1, plannedOtjhHours: 2, untimedActivities: 0 }, liveSession: null,
    activities: [
      { id: 'READ', title: 'Canonical reading', type: 'reading', isQuiz: false, status: 'completed', expectedHours: 1, actualHours: 1, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true },
      { id: 'QUIZ', title: 'Canonical quiz', type: 'quiz', isQuiz: true, quizId: 7, status: 'not-started', expectedHours: 1, actualHours: 0, durationMinutes: null, quizDuration: 10, quizTimeUnit: 'minutes', ksbCodes: [], contentAvailable: true },
    ],
  } }, loading: false, error: null, refresh: vi.fn() };
  // Unified routes now receive one full Studio response, not a plan + detail.
  mocks.learning.weekly = { real: mocks.detail.data, loading: false, loadError: null, refresh: vi.fn() };
}

function view() {
  return render(<MemoryRouter initialEntries={['/studio/week/M1/slot%3AM1%3A2']}><Routes>
    <Route path="/studio/week/:moduleId/:weekId" element={<StudioWeekPage />} />
  </Routes></MemoryRouter>);
}

afterEach(cleanup);

describe('Studio Week Overview', () => {
  it.each(['commercial', 'apprenticeship'] as const)('keeps %s assigned Point route and canonical week content', kind => {
    prepare(kind);
    view();
    expect(screen.getByRole('heading', { name: 'Week 2' })).toBeVisible();
    expect(screen.getByText('Use this week to compare suitable channels.')).toBeVisible();
    expect(screen.getByText('Choose a channel using campaign evidence')).toBeVisible();
    expect(screen.getByText('Channel choices')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open Channel choices' }))
      .toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A2/point/P1');
    expect(screen.queryByText('Canonical reading')).toBeNull();
    expect(screen.queryByText('Canonical quiz')).toBeNull();
    expect(screen.getByText('1/2 activities complete')).toBeVisible();
  });

  it('navigates only to adjacent weeks returned by the canonical module spine', () => {
    prepare();
    view();
    expect(screen.getByRole('link', { name: 'Previous week: Week 1' })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A1');
    expect(screen.getByRole('link', { name: 'Next week: Week 3' })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A3');
  });

  it('does not render a route that is absent from the assigned weekly spine', () => {
    prepare();
    mocks.learning = { ...mocks.learning, weekly: { ...(mocks.learning.weekly as object), real: { modules: [], weeks: [], selectedWeek: null } } };
    view();
    expect(screen.getByRole('heading', { name: 'This assigned week is not available' })).toBeVisible();
    expect(screen.queryByText('Canonical reading')).toBeNull();
  });
});
