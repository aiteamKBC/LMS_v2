import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ComponentProps } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { LearnerDashboardHero } from './LearnerDashboardHero';

const allModulesHref = '/learner/my-learning/commercial/42';
const currentModule = {
  id: 'M1',
  title: 'Current teaching module',
  href: `${allModulesHref}?subject=current:M1`,
};

function renderHero(overrides: Partial<ComponentProps<typeof LearnerDashboardHero>> = {}) {
  render(
    <MemoryRouter initialEntries={['/dashboard']}>
      <Routes>
        <Route path="/dashboard" element={<LearnerDashboardHero
          avatar={null}
          name="Example Learner"
          cohort="Autumn"
          moduleLabel="Module"
          modules={[]}
          modulesReady
          modulePlaceholder="Loading modules"
          allModulesHref={allModulesHref}
          employer="Example Employer"
          organization="Example Organization"
          coach="Example Coach"
          status="Active"
          startDate="1 September"
          plannedEnd="31 May"
          loading={false}
          onContinue={vi.fn()}
          onOpenMap={vi.fn()}
          {...overrides}
        />} />
        <Route path={allModulesHref} element={<h1>My Learning</h1>} />
      </Routes>
    </MemoryRouter>,
  );
  return within(screen.getByRole('region', { name: 'Module' }));
}

describe('learner dashboard module card', () => {
  it('shows the empty state and opens My Learning through its only link', async () => {
    const user = userEvent.setup();
    const card = renderHero();
    expect(card.getByRole('status')).toHaveTextContent('No active module');
    const link = card.getByRole('link', { name: 'View modules' });
    expect(card.getAllByRole('link')).toEqual([link]);
    await user.click(link);
    expect(screen.getByRole('heading', { name: 'My Learning' })).toBeVisible();
  });

  it('shows the current module and the header link when a module is active', () => {
    const card = renderHero({ modules: [currentModule] });
    expect(card.getByRole('link', { name: currentModule.title })).toHaveAttribute('href', currentModule.href);
    expect(card.getByRole('link', { name: 'View all' })).toHaveAttribute('href', allModulesHref);
    expect(card.queryByRole('link', { name: 'View modules' })).toBeNull();
  });

  it('shows the loading state while waiting for modules', () => {
    const card = renderHero({ modulesReady: false, loading: true });
    expect(card.getByRole('status', { name: 'Loading modules' })).toBeVisible();
    expect(card.queryByRole('link', { name: 'View modules' })).toBeNull();
  });

  it('shows unavailable when the module list fails to load', () => {
    const card = renderHero({ modulesReady: false, modulePlaceholder: 'Unavailable' });
    expect(card.getByRole('status')).toHaveTextContent('Unavailable');
    expect(card.queryByRole('link', { name: 'View modules' })).toBeNull();
  });

  it('shows the empty message without a navigation link in read-only mode', () => {
    const card = renderHero({ readOnlyModules: true });
    expect(card.getByRole('status')).toHaveTextContent('No active module');
    expect(card.queryByRole('link')).toBeNull();
  });
});
