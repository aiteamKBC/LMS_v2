import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { StrictMode, useState } from 'react';
import { BrowserRouter, Link, Route, Routes, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, expect, it } from 'vitest';
import { UnsavedReviewChangesDialog } from './UnsavedReviewChangesDialog';
import { useUnsavedReviewGuard } from './useUnsavedReviewGuard';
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
