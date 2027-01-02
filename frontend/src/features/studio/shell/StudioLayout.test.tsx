import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { clearLearningViewSelection, readLearningViewSelection } from '@/features/learning-view/session';
import StudioLayout from './StudioLayout';
import type { ReactNode } from 'react';
import type { WeeklyLearningDetail } from '@/api/weeklyLearning';

vi.mock('@/features/learning-view/StudioEligibilityGate', () => ({ StudioEligibilityGate: ({ children }: { children: ReactNode }) => children }));

const mocks = vi.hoisted(() => ({
  plan: null as WeeklyLearningDetail | null,
  logout: vi.fn(),
  account: {
    id: 42,
    role: 'learner',
    displayName: 'Test Learner',
    email: 'learner@example.test',
  },
}));

vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ auth: { account: mocks.account }, logout: mocks.logout }),
}));

vi.mock('../lovable/context', async original => {
  const actual = await original<typeof import('../lovable/context')>();
  return { ...actual, useReferenceStudio: () => {
    const context = actual.useReferenceStudio();
    return mocks.plan ? { ...context, weekly: { ...context.weekly, real: mocks.plan } } : context;
  } };
});

function view(path = '/studio') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/studio" element={<StudioLayout />}>
          <Route index element={<h1>Studio content</h1>} />
          <Route path="calendar" element={<h1>Calendar foundation</h1>} />
          <Route path="assignments" element={<h1>Current monthly assignment</h1>} />
          <Route path="week/:moduleId/:weekId" element={<h1>Week foundation</h1>} />
          <Route path="week/:moduleId/:weekId/point/:pointId" element={<h1>Point foundation</h1>} />
        </Route>
        <Route path="/learner/home" element={<h1>Tab View destination</h1>} />
        <Route path="/learning-view" element={<h1>Learning view chooser</h1>} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mocks.plan = null;
  clearLearningViewSelection();
  mocks.logout.mockClear();
});
afterEach(() => {
  cleanup();
  clearLearningViewSelection();
});

describe('Studio shell', () => {
  it.each([
    ['Week 06 — Initiating Projects and Integrating Plans', '06'],
    ['week 03: Planning', '03'],
    ['Reading week', '07'],
    ['Week 0 | Planning', '07'],
    ['Week 6.5 | Planning', '07'],
  ])('uses the content week label in the header without changing the scheduled week: %s', (title, number) => {
    mocks.plan = { id: '42', modules: [{ id: 'M1', title: 'Assigned module' }],
      weeks: [{ id: 'slot:M1:7', moduleId: 'M1', weekId: 'W6', slotNumber: 7, weekNumber: 7,
        kind: 'live-session', title, startDate: '2026-12-01', endDate: '2026-12-07', status: 'current',
        progress: 25, completedActivities: 1, totalActivities: 4, attendance: 'unmarked',
        sessionState: 'unmarked', holidayNote: '', holidays: [] }],
      selectedWeek: { weekId: 'slot:M1:7', liveSession: null, activities: [],
        summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 1, plannedOtjhHours: 4, untimedActivities: 0 } },
    };
    const original = JSON.stringify(mocks.plan);
    view('/studio/week/M1/slot%3AM1%3A7');
    expect(screen.getByRole('banner')).toHaveTextContent(`Assigned module · Week ${number}`);
    expect(screen.getByRole('heading', { name: 'Week foundation' })).toBeVisible();
    expect(JSON.stringify(mocks.plan)).toBe(original);
  });

  it('renders the reference workspace heading and nested page on direct refresh', () => {
    view('/studio/calendar');
    expect(screen.getByText('LMS Studio')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Calendar foundation' })).toBeVisible();
    expect(screen.getByRole('banner')).toHaveTextContent('Calendar');
    expect(readLearningViewSelection(mocks.account.id)).toBe('studio');
  });

  it('keeps a historical week link in the persistent Studio workspace', () => {
    view('/studio/week/M1/slot%3AM1%3A2');
    expect(screen.getByRole('heading', { name: 'Week foundation' })).toBeVisible();
    expect(screen.getByRole('banner')).toHaveTextContent('Your learning week');
    expect(readLearningViewSelection(mocks.account.id)).toBe('studio');
  });

  it('keeps a historical Point link in the persistent Studio workspace', () => {
    view('/studio/week/M1/slot%3AM1%3A2/point/P1');
    expect(screen.getByRole('heading', { name: 'Point foundation' })).toBeVisible();
    expect(screen.getByRole('banner')).toHaveTextContent('Your learning week');
    expect(readLearningViewSelection(mocks.account.id)).toBe('studio');
  });

  it('keeps mobile navigation open until its close button is used', () => {
    view();
    fireEvent.click(screen.getByRole('button', { name: 'Open Studio navigation' }));
    const mobileNavigation = screen.getByRole('dialog', { name: 'Modules & weeks' });
    expect(mobileNavigation).toBeVisible();
    expect(within(mobileNavigation).queryByRole('link', { name: 'Learning Assistant' })).toBeNull();
    expect(within(mobileNavigation).queryByRole('link', { name: 'My Learning' })).toBeNull();
    for (const name of ['Current week', 'Reminders', 'Learning Record', 'Assignments', 'Community']) {
      expect(within(mobileNavigation).queryByRole('link', { name })).toBeNull();
    }
    expect(within(mobileNavigation).queryByText('More in Studio')).toBeNull();
    expect(within(mobileNavigation).queryByRole('button', { name: 'Switch to Tab View' })).toBeNull();
    expect(within(mobileNavigation).queryByRole('button', { name: 'Sign out' })).toBeNull();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(mobileNavigation).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Close Modules & weeks' }));
    expect(screen.queryByRole('dialog', { name: 'Modules & weeks' })).toBeNull();
  });

  it('keeps navigation transient instead of rendering a permanent sidebar', () => {
    view();
    expect(screen.queryByRole('navigation', { name: 'Studio navigation' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'Calendar' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Open Studio navigation' }));
    expect(within(screen.getByRole('dialog', { name: 'Modules & weeks' })).getByRole('link', { name: 'Calendar' })).toHaveAttribute('href', '/studio/calendar');
  });

  it('preserves the Assignments route independently of the module-only drawer', () => {
    view('/studio/assignments');
    expect(screen.getByRole('heading', { name: 'Current monthly assignment' })).toBeVisible();
    expect(screen.queryByRole('dialog', { name: 'Modules & weeks' })).toBeNull();
    expect(screen.getByRole('banner')).toHaveTextContent('Assignments');
  });

  it('provides account actions without replacing the authenticated session', () => {
    view();
    fireEvent.click(screen.getByRole('button', { name: 'Open Studio account menu' }));
    expect(screen.getByRole('dialog', { name: 'Your account' })).toBeVisible();
    expect(screen.queryByRole('dialog', { name: 'Modules & weeks' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Switch to Tab View' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(mocks.logout).toHaveBeenCalledOnce();
  });

  it('switches to Tab View only through an explicit action', () => {
    view();
    expect(readLearningViewSelection(mocks.account.id)).toBe('studio');
    fireEvent.click(screen.getByRole('button', { name: 'Open Studio account menu' }));
    fireEvent.click(screen.getByRole('button', { name: 'Switch to Tab View' }));
    expect(screen.getByRole('heading', { name: 'Tab View destination' })).toBeVisible();
    expect(readLearningViewSelection(mocks.account.id)).toBe('tab');
  });

  it('keeps the account dropdown open on toggle, outside click and Escape, then restores focus after X', () => {
    view();
    const trigger = screen.getByRole('button', { name: 'Open Studio account menu' });
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(trigger);
    fireEvent.pointerDown(screen.getByRole('heading', { name: 'Studio content' }));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: 'Your account' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Close Your account' }));
    expect(screen.queryByRole('dialog', { name: 'Your account' })).toBeNull();
    expect(trigger).toHaveFocus();
  });
});
