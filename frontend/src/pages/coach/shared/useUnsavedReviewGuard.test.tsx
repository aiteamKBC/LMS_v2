import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { StrictMode, useState } from 'react';
import { BrowserRouter, Link, Route, Routes, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { UnsavedReviewChangesDialog } from './UnsavedReviewChangesDialog';
import { useUnsavedReviewGuard } from './useUnsavedReviewGuard';
import { guardUnsavedWork } from '@/lib/unsavedWork';
import { installReviewHistoryGuard } from '@/lib/reviewHistoryGuard';

// Same ordering as main.tsx: history interception is installed before the router.
installReviewHistoryGuard();

function Review() {
  const [answer, setAnswer] = useState('');
  const navigate = useNavigate();
  const guard = useUnsavedReviewGuard(Boolean(answer));
  return <>
    <label>Answer<input value={answer} onChange={event => setAnswer(event.target.value)} /></label>
    <Link to="/other">Other link</Link>
    <Link to="/other" target="_blank">Open separately</Link>
    <Link to="#details">Same review</Link>
    <button onClick={() => navigate('/other')}>Other action</button>
    <button onClick={() => navigate('/other', { replace: true })}>Replace action</button>
    {guard.leavePending && <UnsavedReviewChangesDialog saving={false} canSave
      onStay={guard.cancelLeave} onLeave={guard.confirmLeave} onSaveAndLeave={guard.confirmLeave} />}
  </>;
}

// This button sits outside the review, as does the real workspace Back button.
function WorkspaceBack() {
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>Workspace Back</button>;
}
function App() {
  return <StrictMode><BrowserRouter><WorkspaceBack /><Routes>
    <Route path="/start" element={<Link to="/review">Open review</Link>} />
    <Route path="/review" element={<Review />} />
    <Route path="/other" element={<Link to="/start">Other page</Link>} />
  </Routes></BrowserRouter></StrictMode>;
}
beforeEach(() => window.history.replaceState({ idx: 0 }, '', '/start'));
afterEach(() => { cleanup(); window.history.replaceState({ idx: 0 }, '', '/'); });
async function openReview(dirty = true) {
  render(<App />); fireEvent.click(screen.getByRole('link', { name: 'Open review' }));
  const field = await screen.findByRole('textbox', { name: 'Answer' });
  if (dirty) fireEvent.change(field, { target: { value: 'Unsaved answer' } });
  return field;
}

it.each(['Other link', 'Other action', 'Replace action', 'Workspace Back'])('guards %s, preserves answers on Stay, then replays the requested action', async name => {
  const field = await openReview();
  const exit = screen.getByRole(name === 'Other link' ? 'link' : 'button', { name });
  fireEvent.click(exit);
  expect(await screen.findByRole('dialog')).toBeVisible(); expect(window.location.pathname).toBe('/review');
  fireEvent.click(screen.getByRole('button', { name: 'Stay on this review' }));
  expect(field).toHaveValue('Unsaved answer'); expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  fireEvent.click(exit); fireEvent.click(await screen.findByRole('button', { name: 'Leave without saving' }));
  await waitFor(() => expect(window.location.pathname).toBe(name === 'Workspace Back' ? '/start' : '/other'));
});

it('restores the review before asking after browser Back, then can replay Back', async () => {
  await openReview();
  await act(async () => { window.history.back(); });
  expect(await screen.findByRole('dialog')).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Answer' })).toHaveValue('Unsaved answer');
  expect(window.location.pathname).toBe('/review');
  fireEvent.click(screen.getByRole('button', { name: 'Stay on this review' }));
  await act(async () => { window.history.back(); });
  fireEvent.click(await screen.findByRole('button', { name: 'Leave without saving' }));
  expect(await screen.findByRole('link', { name: 'Open review' })).toBeVisible();
});

it('protects browser Forward and returns to the exact current entry on Stay', async () => {
  window.history.replaceState({ idx: 0 }, '', '/review');
  window.history.pushState({ idx: 1 }, '', '/other');
  await act(async () => { window.history.back(); });
  await waitFor(() => expect(window.location.pathname).toBe('/review'));
  render(<App />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Answer' }), { target: { value: 'Forward draft' } });
  await act(async () => { window.history.forward(); });
  expect(await screen.findByRole('dialog')).toBeVisible();
  expect(window.location.pathname).toBe('/review');
  fireEvent.click(screen.getByRole('button', { name: 'Leave without saving' }));
  expect(await screen.findByRole('link', { name: 'Other page' })).toBeVisible();
});

it('keeps answers on Back to an entry without a router index', async () => {
  window.history.replaceState(null, '', '/start'); window.history.pushState(null, '', '/review');
  render(<App />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Answer' }), { target: { value: 'Legacy entry draft' } });
  await act(async () => { window.history.back(); });
  expect(await screen.findByRole('dialog')).toBeVisible();
  expect(window.location.pathname).toBe('/review');
  expect(screen.getByRole('textbox', { name: 'Answer' })).toHaveValue('Legacy entry draft');
});

it('warns on reload/tab close only while dirty and removes the warning on unmount', async () => {
  const answer = await openReview(false);
  const warn = () => { const event = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(event); return event.defaultPrevented; };
  expect(warn()).toBe(false);
  fireEvent.change(answer, { target: { value: 'Unsaved' } }); expect(warn()).toBe(true);
  fireEvent.change(answer, { target: { value: '' } }); expect(warn()).toBe(false);
  fireEvent.change(answer, { target: { value: 'Unsaved' } }); cleanup(); expect(warn()).toBe(false);
});

it('does not block clean navigation or leave a guard on the next page', async () => {
  await openReview(false); fireEvent.click(screen.getByRole('link', { name: 'Other link' }));
  fireEvent.click(await screen.findByRole('link', { name: 'Other page' }));
  expect(await screen.findByRole('link', { name: 'Open review' })).toBeVisible();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('allows in-page anchors and opening a separate tab without a leave prompt', async () => {
  await openReview();
  fireEvent.click(screen.getByRole('link', { name: 'Same review' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('link', { name: 'Open separately' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(window.location.pathname).toBe('/review');
});

function TestRoutes() {
  return <BrowserRouter><Routes>
    <Route path="/start" element={<Link to="/review">Open review</Link>} />
    <Route path="/review" element={<Review />} />
    <Route path="/other" element={<p>Other page</p>} />
  </Routes></BrowserRouter>;
}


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
