import { render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import App from './App';

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, '', '/');
});

it('renders the public unsubscribe page without checking the LMS session', async () => {
  window.history.replaceState(null, '', `/unsubscribe/monthly-learner-resources?token=${'a'.repeat(64)}`);
  const fetch = vi.fn().mockRejectedValue(new Error('session unavailable'));
  vi.stubGlobal('fetch', fetch);

  render(<App />);

  expect(await screen.findByRole('heading', { name: 'Confirm unsubscribe' })).toBeInTheDocument();
  expect(screen.queryByText('Could not load your session')).not.toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
});

it('shows the missing-token state without checking the LMS session', async () => {
  window.history.replaceState(null, '', '/unsubscribe/monthly-learner-resources');
  const fetch = vi.fn().mockRejectedValue(new Error('session unavailable'));
  vi.stubGlobal('fetch', fetch);

  render(<App />);

  expect(await screen.findByRole('heading', { name: 'Link unavailable' })).toBeInTheDocument();
  expect(screen.queryByText('Could not load your session')).not.toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
});
