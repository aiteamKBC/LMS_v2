import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LearnerPresentationSettings } from './LearnerPresentationSettings';
import { learnerPresentationSettings } from '@/api/learnerPresentation';

const session = vi.hoisted(() => ({ role: 'admin' }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { role: session.role } } }) }));
vi.mock('@/api/learnerPresentation', () => ({ learnerPresentationSettings: vi.fn() }));
beforeEach(() => {
  session.role = 'admin'; vi.clearAllMocks();
  vi.mocked(learnerPresentationSettings).mockImplementation(async (id, change) => ({ learnerId: id,
    showRequiredActivitiesOnly: change?.enabled ?? false, csrfToken: 'synthetic-csrf' }));
});
afterEach(cleanup);

it('loads the saved policy and independently saves both directions with CSRF', async () => {
  render(<LearnerPresentationSettings learnerId="11" />);
  const checkbox = screen.getByRole('checkbox', { name: 'Show Required Activities Only' });
  expect(checkbox).toBeDisabled();
  await waitFor(() => expect(checkbox).toBeEnabled());
  expect(checkbox).not.toBeChecked();
  fireEvent.click(checkbox);
  await waitFor(() => expect(checkbox).toBeChecked());
  expect(learnerPresentationSettings).toHaveBeenLastCalledWith('11', { enabled: true, csrfToken: 'synthetic-csrf' });
  fireEvent.click(checkbox);
  await waitFor(() => expect(checkbox).not.toBeChecked());
  expect(learnerPresentationSettings).toHaveBeenLastCalledWith('11', { enabled: false, csrfToken: 'synthetic-csrf' });
  expect(screen.getByRole('status')).toHaveTextContent('saved');
});

it.each(['learner', 'staff', 'coach', 'employer'])('does not expose configuration to %s', role => {
  session.role = role;
  render(<LearnerPresentationSettings learnerId="11" />);
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(learnerPresentationSettings).not.toHaveBeenCalled();
});

it('shows a save error and keeps the last confirmed setting', async () => {
  render(<LearnerPresentationSettings learnerId="11" />);
  const checkbox = screen.getByRole('checkbox');
  await waitFor(() => expect(checkbox).toBeEnabled());
  vi.mocked(learnerPresentationSettings).mockRejectedValueOnce(new Error('Save unavailable'));
  fireEvent.click(checkbox);
  expect(await screen.findByRole('alert')).toHaveTextContent('Save unavailable');
  expect(checkbox).not.toBeChecked();
});

it('hides the previous learner while loading a different learner', async () => {
  vi.mocked(learnerPresentationSettings).mockResolvedValueOnce({ learnerId: '11', showRequiredActivitiesOnly: true, csrfToken: 'token' });
  const page = render(<LearnerPresentationSettings learnerId="11" />);
  await waitFor(() => expect(screen.getByRole('checkbox')).toBeChecked());
  page.rerender(<LearnerPresentationSettings learnerId="12" />);
  expect(screen.getByRole('checkbox')).toBeDisabled();
  await waitFor(() => expect(screen.getByRole('checkbox')).toBeEnabled());
  expect(screen.getByRole('checkbox')).not.toBeChecked();
});
