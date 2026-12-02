import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { isRecordedPath } from '@/lib/activityTrail';
import MonthlyLearnerUnsubscribePage from './page';

const token = 'a'.repeat(64);

beforeEach(() => {
  window.history.replaceState(null, '', `/unsubscribe/monthly-learner-resources?token=${token}`);
  vi.stubGlobal('fetch', vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, '', '/');
});

describe('monthly learner unsubscribe', () => {
  it('keeps the public page out of the authenticated activity trail', () => {
    expect(isRecordedPath('/unsubscribe/monthly-learner-resources')).toBe(false);
    expect(isRecordedPath('/unsubscribe/monthly-learner-resources?token=secret')).toBe(false);
    expect(isRecordedPath('/coach/caseload')).toBe(true);
  });

  it('shows confirmation without submitting or leaving the token in the URL', () => {
    render(<MonthlyLearnerUnsubscribePage />);
    expect(screen.getByText('Are you sure you want to stop receiving monthly learner resource reminders?')).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
    expect(window.location.search).toBe('');
  });

  it('submits on confirmation to the same-origin API and shows success', async () => {
    vi.mocked(fetch).mockResolvedValue({ status: 200, json: async () => ({ status: 'success' }) } as Response);
    render(<MonthlyLearnerUnsubscribePage />);
    fireEvent.click(screen.getByRole('button', { name: 'Confirm unsubscribe' }));
    await waitFor(() => expect(screen.getByText('You have successfully unsubscribed from monthly learner resource reminders.')).toBeInTheDocument());
    expect(fetch).toHaveBeenCalledOnce();
    const [url, options] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe('/login_api/public/monthly-learner-resources/unsubscribe/');
    expect(options?.method).toBe('POST');
    expect(JSON.parse(String(options?.body))).toEqual({ token });
    expect(window.history.state.kbcMonthlyUnsubscribeToken).toBeUndefined();
  });

  it('shows an invalid link without submitting a malformed token', () => {
    window.history.replaceState(null, '', '/unsubscribe/monthly-learner-resources?token=bad');
    render(<MonthlyLearnerUnsubscribePage />);
    expect(screen.getByText('This unsubscribe link is invalid or no longer available.')).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('shows the upstream invalid response and a retriable error separately', async () => {
    vi.mocked(fetch).mockResolvedValueOnce({ status: 400, json: async () => ({ status: 'invalid' }) } as Response);
    const { unmount } = render(<MonthlyLearnerUnsubscribePage />);
    fireEvent.click(screen.getByRole('button', { name: 'Confirm unsubscribe' }));
    await waitFor(() => expect(screen.getByText('This unsubscribe link is invalid or no longer available.')).toBeInTheDocument());
    unmount();

    window.history.replaceState(null, '', `/unsubscribe/monthly-learner-resources?token=${token}`);
    vi.mocked(fetch).mockRejectedValueOnce(new Error('offline'));
    render(<MonthlyLearnerUnsubscribePage />);
    fireEvent.click(screen.getByRole('button', { name: 'Confirm unsubscribe' }));
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('We could not save your preference. Please try again.'));
    expect(screen.getByRole('button', { name: 'Confirm unsubscribe' })).toBeEnabled();
  });
});
