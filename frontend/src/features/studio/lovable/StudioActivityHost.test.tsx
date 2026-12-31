import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { CanonicalWeek } from '@/api/weeklyLearning';
import { StudioActivityHost } from './StudioActivityHost';
import { referenceActivity } from './model';

const state = vi.hoisted(() => ({ role: 'learner', subjectId: '42', kind: 'commercial', engine: vi.fn() }));
vi.mock('./context', () => ({ useReferenceStudio: () => ({ identity: { kind: 'commercial', id: '42' } }) }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { role: state.role, subjectType: 'learner', subjectId: state.subjectId, learnerType: state.kind } } }) }));
vi.mock('@/pages/learner/video-watch/page', () => ({ default: (props: unknown) => { state.engine(props); return <div>Canonical slides workspace<input aria-label="Unsaved value" /></div>; } }));
const week = { id: 'slot:M1:1', moduleId: 'M1', weekId: 'W1', slotNumber: 1, weekNumber: 1, kind: 'live-session', title: 'Week' } as CanonicalWeek;
const activity = referenceActivity({ id: 'DECK', title: 'Assigned deck', type: 'powerpoint', isQuiz: false, status: 'not-started', expectedHours: 0, actualHours: 0, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true });
beforeEach(() => { state.role = 'learner'; state.subjectId = '42'; state.kind = 'commercial'; state.engine.mockClear(); });
afterEach(cleanup);

it('embeds the canonical slides workspace and preserves it until X', async () => {
  const close = vi.fn();
  render(<MemoryRouter><StudioActivityHost activity={activity} week={week} readings={[]} onOpen={vi.fn()} onClose={close} /></MemoryRouter>);
  await screen.findByText('Canonical slides workspace');
  expect(state.engine).toHaveBeenCalledWith({ studio: { kind: 'commercial', id: '42', componentId: 'DECK', readOnly: false, backHref: '/studio/week/M1/slot%3AM1%3A1', presentationOnly: true } });
  expect(screen.queryByRole('link', { name: 'Open activity' })).toBeNull();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Keep this' } });
  fireEvent.keyDown(document, { key: 'Escape' });
  const backdrop = document.querySelector('.studio-dialog-backdrop');
  if (!backdrop) throw new Error('Missing backdrop');
  fireEvent.click(backdrop);
  expect(close).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('Keep this');
  fireEvent.click(screen.getByRole('button', { name: 'Close Assigned deck' }));
  expect(close).toHaveBeenCalledOnce();
});
it.each(['staff', 'different-owner', 'different-kind'])('preserves read-only scope for %s', async variant => {
  if (variant === 'staff') state.role = 'staff';
  if (variant === 'different-owner') state.subjectId = '99';
  if (variant === 'different-kind') state.kind = 'apprenticeship';
  render(<MemoryRouter><StudioActivityHost activity={activity} week={week} readings={[]} onOpen={vi.fn()} onClose={vi.fn()} /></MemoryRouter>);
  await screen.findByText('Canonical slides workspace');
  expect(state.engine).toHaveBeenCalledWith(expect.objectContaining({ studio: expect.objectContaining({ readOnly: true, componentId: 'DECK' }) }));
});

it('opens the canonical live activity in a wide dialog with unchanged identity and closes it', async () => {
  const close = vi.fn();
  const activity = referenceActivity({ id: 'LIVE', title: 'Session activity', type: 'live_session', isQuiz: false,
    status: 'not-started', expectedHours: 2, actualHours: null, durationMinutes: 120, quizDuration: null,
    quizTimeUnit: null, ksbCodes: [], contentAvailable: true });
  render(<MemoryRouter><StudioActivityHost activity={activity} week={{ moduleId: 'M', slotNumber: 4, kind: 'live-session', title: 'Week 4' } as CanonicalWeek}
    onClose={close} readings={[]} onOpen={vi.fn()} /></MemoryRouter>);
  const dialog = await screen.findByRole('dialog', { name: 'Session activity' });
  expect(await within(dialog).findByText('Canonical slides workspace')).toBeVisible();
  expect(state.engine).toHaveBeenCalledWith({ studio: { kind: 'commercial', id: '42', componentId: 'LIVE', readOnly: false, backHref: '/studio/week/M/slot%3AM%3A4' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Close Session activity' }));
  expect(close).toHaveBeenCalledOnce();
});
