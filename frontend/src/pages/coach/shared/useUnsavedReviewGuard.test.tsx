import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { BrowserRouter, Link, Route, Routes, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { guardUnsavedWork } from '@/lib/unsavedWork';
import { UnsavedReviewChangesDialog } from './UnsavedReviewChangesDialog';
import { useUnsavedReviewGuard } from './useUnsavedReviewGuard';

function Review() {
  const [answer, setAnswer] = useState('');
  const navigate = useNavigate();
  const guard = useUnsavedReviewGuard(Boolean(answer));
  return <>
    <label>Answer<input value={answer} onChange={event => setAnswer(event.target.value)} /></label>
    <Link to="/other">Other link</Link>
    <button type="button" onClick={() => navigate('/other')}>Other action</button>
    {guard.leavePending && <UnsavedReviewChangesDialog saving={false} canSave
      onStay={guard.cancelLeave} onLeave={guard.confirmLeave} onSaveAndLeave={guard.confirmLeave} />}
  </>;
}

function TestRoutes() {
  return <BrowserRouter><Routes>
    <Route path="/start" element={<Link to="/review">Open review</Link>} />
    <Route path="/review" element={<Review />} />
    <Route path="/other" element={<p>Other page</p>} />
  </Routes></BrowserRouter>;
}

beforeEach(() => window.history.replaceState({ idx: 0 }, '', '/start'));
afterEach(() => { cleanup(); window.history.replaceState({ idx: 0 }, '', '/'); });

async function openDirtyReview() {
  render(<TestRoutes />);
  fireEvent.click(screen.getByRole('link', { name: 'Open review' }));
  fireEvent.change(await screen.findByRole('textbox', { name: 'Answer' }), { target: { value: 'Unsaved answer' } });
}

it('keeps unsaved answers when the browser Back button is used', async () => {
  await openDirtyReview();
  await act(async () => { window.history.back(); });
  expect(await screen.findByRole('dialog', { name: 'Save your answers before leaving?' })).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Answer' })).toHaveValue('Unsaved answer');
  fireEvent.click(screen.getByRole('button', { name: 'Stay on this review' }));
  await waitFor(() => expect(window.location.pathname).toBe('/review'));
});

it('continues the browser Back action after the coach chooses to leave', async () => {
  await openDirtyReview();
  await act(async () => { window.history.back(); });
  fireEvent.click(await screen.findByRole('button', { name: 'Leave without saving' }));
  expect(await screen.findByRole('link', { name: 'Open review' })).toBeVisible();
  expect(window.location.pathname).toBe('/start');
});

it('keeps unsaved answers when the previous browser entry has no router index', async () => {
  window.history.replaceState(null, '', '/start');
  window.history.pushState(null, '', '/review');
  render(<TestRoutes />);
  fireEvent.change(await screen.findByRole('textbox', { name: 'Answer' }), { target: { value: 'Unsaved answer' } });
  await act(async () => { window.history.back(); });
  expect(await screen.findByRole('dialog', { name: 'Save your answers before leaving?' })).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Answer' })).toHaveValue('Unsaved answer');
});

it('asks before an in-app link leaves the review', async () => {
  await openDirtyReview();
  fireEvent.click(screen.getByRole('link', { name: 'Other link' }));
  expect(await screen.findByRole('dialog', { name: 'Save your answers before leaving?' })).toBeVisible();
  expect(window.location.pathname).toBe('/review');
  fireEvent.click(screen.getByRole('button', { name: 'Leave without saving' }));
  expect(await screen.findByText('Other page')).toBeVisible();
});

it('asks before a navigation action leaves the review', async () => {
  await openDirtyReview();
  fireEvent.click(screen.getByRole('button', { name: 'Other action' }));
  expect(await screen.findByRole('dialog', { name: 'Save your answers before leaving?' })).toBeVisible();
  expect(window.location.pathname).toBe('/review');
});

it('offers the same confirmation to a shared sign-out action', async () => {
  await openDirtyReview();
  const signOut = vi.fn();
  expect(guardUnsavedWork(signOut)).toBe(true);
  expect(await screen.findByRole('dialog', { name: 'Save your answers before leaving?' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Stay on this review' }));
  expect(signOut).not.toHaveBeenCalled();
  expect(guardUnsavedWork(signOut)).toBe(true);
  fireEvent.click(await screen.findByRole('button', { name: 'Leave without saving' }));
  expect(signOut).toHaveBeenCalledTimes(1);
});

it('requests the browser warning for reload or tab close while answers are unsaved', async () => {
  await openDirtyReview();
  const event = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(event);
  expect(event.defaultPrevented).toBe(true);
});
