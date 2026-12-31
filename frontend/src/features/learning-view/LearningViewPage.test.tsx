import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import LearningViewPage from './LearningViewPage';
import { clearLearningViewSelection, readLearningViewSelection } from './session';
import type { ReactNode } from 'react';

// Choice presentation is exercised under verified access; gate boundaries have their own tests.
vi.mock('./StudioEligibilityGate', () => ({ StudioEligibilityGate: ({ children }: { children: ReactNode }) => children }));

const account = { id: 42, role: 'learner', displayName: 'Test Learner' };
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account } }) }));

function HistoryControls() {
  const navigate = useNavigate();
  return <nav aria-label="Test history"><button type="button" onClick={() => navigate(-1)}>Back</button>
    <button type="button" onClick={() => navigate(1)}>Forward</button></nav>;
}

function view() {
  return render(<MemoryRouter initialEntries={['/learning-view']}><HistoryControls /><Routes>
    <Route path="/learning-view" element={<LearningViewPage />} />
    <Route path="/learner/home" element={<h1>Tab destination</h1>} />
    <Route path="/studio" element={<h1>Studio destination</h1>} />
  </Routes></MemoryRouter>);
}

beforeEach(() => clearLearningViewSelection());
afterEach(() => { cleanup(); clearLearningViewSelection(); });

describe('learning view chooser', () => {
  it('opens the unchanged learner landing page and remembers Tab View', () => {
    view();
    fireEvent.click(screen.getByRole('button', { name: /Tab View/ }));
    expect(screen.getByRole('heading', { name: 'Tab destination' })).toBeInTheDocument();
    expect(readLearningViewSelection(account.id)).toBe('tab');
  });

  it('opens Studio and remembers it for the learner session', () => {
    view();
    fireEvent.click(screen.getByRole('button', { name: /Studio View/ }));
    expect(screen.getByRole('heading', { name: 'Studio destination' })).toBeInTheDocument();
    expect(readLearningViewSelection(account.id)).toBe('studio');
  });

  it('provides a labelled heading, logo and keyboard-operable choices', () => {
    view();
    expect(screen.getByRole('main')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Choose your learning experience' })).toBeVisible();
    expect(screen.getByRole('img', { name: 'Kent Business College' })).toBeVisible();
    for (const choice of screen.getAllByRole('button')) expect(choice).toHaveAttribute('type', 'button');
  });

  it('keeps normal browser back and forward history after a choice', () => {
    view();
    fireEvent.click(screen.getByRole('button', { name: /Studio View/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByRole('heading', { name: 'Choose your learning experience' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Forward' }));
    expect(screen.getByRole('heading', { name: 'Studio destination' })).toBeVisible();
  });
});

