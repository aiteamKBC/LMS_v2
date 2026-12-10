import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { clearLearningViewSelection, readLearningViewSelection, rememberLearningViewSelection } from '@/features/learning-view/session';
import StudioUnavailablePage from './StudioUnavailablePage';

const account = { id: 42, role: 'learner', displayName: 'Test Learner' };
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account } }) }));

beforeEach(() => {
  clearLearningViewSelection();
  rememberLearningViewSelection(account.id, 'studio');
});
afterEach(() => {
  cleanup();
  clearLearningViewSelection();
});

describe('Studio unavailable destinations', () => {
  it('keeps the learner in Studio until an explicit Tab View transition', () => {
    render(
      <MemoryRouter initialEntries={['/studio/calendar']}>
        <Routes>
          <Route path="/studio/calendar" element={<StudioUnavailablePage
            title="Calendar"
            description="Studio calendar is not connected yet."
            tabDestination="/learner/calendar"
            tabLabel="Continue to Calendar in Tab View"
          />} />
          <Route path="/learner/calendar" element={<h1>Existing Calendar</h1>} />
        </Routes>
      </MemoryRouter>,
    );
    expect(readLearningViewSelection(account.id)).toBe('studio');
    fireEvent.click(screen.getByRole('link', { name: 'Continue to Calendar in Tab View' }));
    expect(screen.getByRole('heading', { name: 'Existing Calendar' })).toBeVisible();
    expect(readLearningViewSelection(account.id)).toBe('tab');
  });

  it('does not fabricate a working action for future-only features', () => {
    render(<MemoryRouter><StudioUnavailablePage
      title="Learning Assistant"
      description="The Learning Assistant is not implemented in this release."
    /></MemoryRouter>);
    expect(screen.getByText('Not yet available in Studio')).toBeVisible();
    expect(screen.queryByText(/Continue in Tab View/)).toBeNull();
  });
});
