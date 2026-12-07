import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { clearLearningViewSelection, readLearningViewSelection, rememberLearningViewSelection } from '@/features/learning-view/session';
import StudioPointPage from './StudioPointPage';

const mocks = vi.hoisted(() => ({ learning: {} as Record<string, unknown>, detail: {} as Record<string, unknown> }));
vi.mock('../learning/useStudioLearning', () => ({
  useStudioLearning: () => mocks.learning,
  useStudioWeekDetail: () => mocks.detail,
}));

const weeks = [1, 2, 3].map(slot => ({
  id: `M1:${slot}`, moduleId: 'M1', weekId: `W${slot}`, weekNumber: slot, slotNumber: slot,
  kind: 'live-session', title: `Week ${slot}`, startDate: `2026-12-${String(slot).padStart(2, '0')}`,
  endDate: `2026-12-${String(slot + 6).padStart(2, '0')}`, status: slot === 2 ? 'current' : 'upcoming',
  progress: slot === 2 ? 50 : 0, completedActivities: slot === 2 ? 1 : 0, totalActivities: slot === 2 ? 2 : 0,
  attendance: 'unmarked', sessionState: 'unscheduled', holidayNote: '', holidays: [],
}));

const activities = [
  { id: 'READ', title: 'Canonical reading', type: 'reading', isQuiz: false, status: 'completed', expectedHours: 1, actualHours: 1, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true },
  { id: 'QUIZ', title: 'Canonical quiz', type: 'quiz', isQuiz: true, quizId: 7, status: 'not-started', expectedHours: 1, actualHours: 0, durationMinutes: null, quizDuration: 10, quizTimeUnit: 'minutes', ksbCodes: [], contentAvailable: true },
] as const;

function prepare(kind: 'commercial' | 'apprenticeship' = 'commercial') {
  mocks.learning = {
    identity: { kind, id: '125' },
    summary: { real: { programme: 'Marketing Executive Level 4' }, loading: false, loadError: null, refresh: vi.fn() },
    weekly: { real: { modules: [{ id: 'M1', title: 'Social Media' }], weeks, selectedWeek: null }, loading: false, loadError: null, refresh: vi.fn() },
    points: { data: { weeks: { W2: { moduleId: 'M1', points: [
      { id: 'P0', title: 'Prepare the context', componentIds: [] },
      { id: 'P1', title: 'Channel choices', componentIds: ['READ', 'QUIZ'] },
      { id: 'P2', title: 'Apply the decision', componentIds: [] },
    ] } } }, error: '', loading: false, refresh: vi.fn() },
  };
  mocks.detail = { data: { modules: [{ id: 'M1', title: 'Social Media' }], weeks, selectedWeek: {
    weekId: 'M1:2', introduction: '', learningOutcomes: [],
    summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 1, plannedOtjhHours: 2, untimedActivities: 0 },
    liveSession: null, activities,
  } }, loading: false, error: null, refresh: vi.fn() };
}

function view(pointId = 'P1') {
  return render(<MemoryRouter initialEntries={[`/studio/week/M1/slot%3AM1%3A2/point/${pointId}`]}><Routes>
    <Route path="/studio/week/:moduleId/:weekId/point/:pointId" element={<StudioPointPage />} />
  </Routes></MemoryRouter>);
}

afterEach(() => {
  cleanup();
  clearLearningViewSelection();
});

describe('Studio Learning Point Overview', () => {
  it.each(['commercial', 'apprenticeship'] as const)('uses %s canonical activity routes in a separate tab', kind => {
    prepare(kind);
    rememberLearningViewSelection(42, 'studio');
    view();
    expect(screen.getByRole('heading', { name: 'Channel choices' })).toBeVisible();
    const reading = screen.getByRole('link', { name: 'Open Canonical reading in Tab View (opens in a new tab)' });
    expect(reading).toHaveAttribute('href', `/learner/component/${kind}/125/READ?week=Week%202`);
    expect(reading).toHaveAttribute('target', '_blank');
    expect(reading).toHaveAttribute('rel', 'noopener noreferrer');
    fireEvent.click(reading);
    expect(readLearningViewSelection(42)).toBe('studio');
  });

  it('navigates between configured Points, including empty Points', () => {
    prepare();
    view();
    expect(screen.getByRole('link', { name: 'Previous point: Prepare the context' }))
      .toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A2/point/P0');
    expect(screen.getByRole('link', { name: 'Next point: Apply the decision' }))
      .toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A2/point/P2');
  });

  it('preserves an authored empty Point without fabricating content', () => {
    prepare();
    view('P0');
    expect(screen.getByRole('heading', { name: 'Prepare the context' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'No activities are assigned to this Point' })).toBeVisible();
    expect(screen.queryByText('Canonical reading')).toBeNull();
  });

  it('does not expose a Point absent from the authorized Point response', () => {
    prepare();
    view('OTHER');
    expect(screen.getByRole('heading', { name: 'This assigned learning point is not available' })).toBeVisible();
    expect(screen.queryByText('Canonical reading')).toBeNull();
  });
});
