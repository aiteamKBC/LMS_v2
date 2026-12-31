import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { WorkspaceSwitcher } from './WorkspaceSwitcher';

const session = vi.hoisted(() => ({ isAdmin: true }));
const openTutorDashboard = vi.hoisted(() => vi.fn());
vi.mock('@/router/tutorDashboard', () => ({ openTutorDashboard }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({
  auth: { isAuthenticated: true, account: {} }, isAdmin: session.isAdmin,
}) }));
vi.mock('@/lib/portalWorkspaces', () => {
  const workspaces = [
    { slug: 'integrations', label: 'HR System', path: '/workspace/hr-system', icon: 'ri-links-line', blurb: 'HR' },
    { slug: 'coach', label: 'Coach', path: '/workspace/coach', icon: 'ri-user-line', blurb: 'Coaching' },
    { slug: 'learner', label: 'Learner', path: '/workspace/learner', icon: 'ri-user-line', blurb: 'Learning' },
    { slug: 'tutor', label: 'Tutor', path: '/workspace/tutor', icon: 'ri-user-line', blurb: 'Teaching' },
  ];
  return { workspacesFor: () => workspaces, grantedWorkspacesFor: () => workspaces, activeWorkspace: () => null };
});

afterEach(() => { cleanup(); openTutorDashboard.mockClear(); });

it.each([true, false])('places HR last with a Draft label and keeps navigation available (admin: %s)', isAdmin => {
  session.isAdmin = isAdmin;
  render(<MemoryRouter initialEntries={['/']}><WorkspaceSwitcher /><Routes><Route path="/workspace/hr-system" element={<div>HR destination</div>} /></Routes></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: /workspaces/i }));
  const items = within(screen.getByRole('menu')).getAllByRole('menuitem');
  expect(items.map(item => item.textContent)).toEqual(['CoachCoaching', 'LearnerLearning', 'TutorTeachingOpens an external website', 'HR SystemDraftHR']);
  fireEvent.click(items[3]);
  expect(screen.getByText('HR destination')).toBeInTheDocument();
});

it.each([true, false])('shows Tutor as an external destination and preserves keyboard navigation (admin: %s)', isAdmin => {
  session.isAdmin = isAdmin;
  render(<MemoryRouter initialEntries={['/']}><WorkspaceSwitcher /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: /workspaces/i }));
  const tutor = screen.getByRole('menuitem', { name: /Tutor.*Opens an external website/i });
  expect(tutor.querySelector('.lucide-external-link')).toBeInTheDocument();
  fireEvent.mouseEnter(tutor);
  fireEvent.keyDown(screen.getByRole('menu'), { key: 'Enter' });
  expect(openTutorDashboard).toHaveBeenCalledOnce();
});

it('opens Tutor directly when clicked', () => {
  session.isAdmin = true;
  render(<MemoryRouter><WorkspaceSwitcher /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: /workspaces/i }));
  fireEvent.click(screen.getByRole('menuitem', { name: /Tutor.*Opens an external website/i }));
  expect(openTutorDashboard).toHaveBeenCalledOnce();
});
