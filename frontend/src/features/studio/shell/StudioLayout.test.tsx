import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { clearLearningViewSelection, readLearningViewSelection } from '@/features/learning-view/session';
import StudioLayout from './StudioLayout';

const mocks = vi.hoisted(() => ({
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
  clearLearningViewSelection();
  mocks.logout.mockClear();
});
afterEach(() => {
  cleanup();
  clearLearningViewSelection();
});

describe('Studio shell', () => {
  it('renders official branding, shared navigation and the nested page on direct refresh', () => {
    view('/studio/calendar');
    expect(screen.getAllByRole('img', { name: 'Kent Business College' }).length).toBeGreaterThan(0);
    expect(screen.getByRole('heading', { name: 'Calendar foundation' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Calendar' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('navigation', { name: 'Breadcrumb' })).toHaveTextContent('Calendar');
    expect(readLearningViewSelection(mocks.account.id)).toBe('studio');
  });

  it('keeps a direct Week Overview inside Studio with an honest breadcrumb', () => {
    view('/studio/week/M1/slot%3AM1%3A2');
    expect(screen.getByRole('heading', { name: 'Week foundation' })).toBeVisible();
    expect(screen.getByRole('navigation', { name: 'Breadcrumb' })).toHaveTextContent('Week Overview');
    expect(readLearningViewSelection(mocks.account.id)).toBe('studio');
  });

  it('keeps a direct Point Overview inside Studio with an honest breadcrumb', () => {
    view('/studio/week/M1/slot%3AM1%3A2/point/P1');
    expect(screen.getByRole('heading', { name: 'Point foundation' })).toBeVisible();
    expect(screen.getByRole('navigation', { name: 'Breadcrumb' })).toHaveTextContent('Point Overview');
    expect(readLearningViewSelection(mocks.account.id)).toBe('studio');
  });

  it('opens keyboard-accessible mobile navigation and closes it with Escape', () => {
    view();
    fireEvent.click(screen.getByRole('button', { name: 'Open Studio navigation' }));
    const mobileNavigation = screen.getByRole('dialog', { name: 'Studio navigation menu' });
    expect(mobileNavigation).toBeVisible();
    expect(within(mobileNavigation).getByRole('link', { name: 'Community' }))
      .toHaveAttribute('href', '/studio/community');
    expect(within(mobileNavigation).queryByRole('link', { name: 'Learning Assistant' })).toBeNull();
    expect(within(mobileNavigation).queryByRole('link', { name: 'My Learning' })).toBeNull();
    for (const name of ['Home', 'Calendar', 'Reminders', 'Learning Record', 'Assignments']) {
      expect(within(mobileNavigation).getByRole('link', { name })).toBeVisible();
    }
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Studio navigation menu' })).toBeNull();
  });

  it('removes My Learning from desktop navigation while retaining the other destinations', () => {
    view();
    const navigation = screen.getByRole('navigation', { name: 'Studio navigation' });
    expect(within(navigation).queryByRole('link', { name: 'My Learning' })).toBeNull();
    expect(within(navigation).getAllByRole('link').map(link => link.textContent)).toEqual([
      'Home', 'Calendar', 'Reminders', 'Learning Record', 'Assignments', 'Community',
    ]);
  });

  it('opens Assignments inside Studio and closes the mobile drawer', () => {
    view();
    fireEvent.click(screen.getByRole('button', { name: 'Open Studio navigation' }));
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Studio navigation menu' })).getByRole('link', { name: 'Assignments' }));
    expect(screen.getByRole('heading', { name: 'Current monthly assignment' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Assignments' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('dialog', { name: 'Studio navigation menu' })).toBeNull();
    expect(screen.getByRole('navigation', { name: 'Breadcrumb' })).toHaveTextContent('Assignments');
  });

  it('provides account actions without replacing the authenticated session', () => {
    view();
    fireEvent.click(screen.getByRole('button', { name: /Test Learner/ }));
    expect(screen.getByRole('menu', { name: 'Studio account' })).toBeVisible();
    expect(screen.getByRole('menuitem', { name: 'Switch learning view' })).toHaveAttribute('href', '/learning-view');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }));
    expect(mocks.logout).toHaveBeenCalledOnce();
  });

  it('switches to Tab View only through an explicit action', () => {
    view();
    expect(readLearningViewSelection(mocks.account.id)).toBe('studio');
    fireEvent.click(screen.getByRole('button', { name: 'Switch to Tab View' }));
    expect(screen.getByRole('heading', { name: 'Tab View destination' })).toBeVisible();
    expect(readLearningViewSelection(mocks.account.id)).toBe('tab');
  });
});
