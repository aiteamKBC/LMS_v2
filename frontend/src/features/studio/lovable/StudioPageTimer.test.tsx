import { StrictMode } from 'react';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { StudioPageTimer } from './StudioPageTimer';

beforeEach(() => {
  window.localStorage.clear();
  vi.useFakeTimers();
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.useRealTimers(); });
const advance = (milliseconds: number) => act(() => { vi.advanceTimersByTime(milliseconds); });
const clock = () => screen.getByRole('timer');

it('pauses for activities and resumes the exact prior page time without counting the pause', () => {
  const memory = { current: new Map<string, number>() };
  const view = render(<StudioPageTimer memory={memory} scope="learner:week" paused={false} />);
  advance(2500);
  view.rerender(<StudioPageTimer memory={memory} scope="learner:week" paused />);
  advance(10000);
  expect(clock()).toHaveTextContent('00:00:02');
  expect(screen.getByText('Paused')).toBeVisible();
  view.rerender(<StudioPageTimer memory={memory} scope="learner:week" paused={false} />);
  advance(1500);
  view.rerender(<StudioPageTimer memory={memory} scope="learner:week" paused />);
  expect(clock()).toHaveTextContent('00:00:04');
  expect(memory.current.get('learner:week')).toBe(4000);
});

it('preserves time on route unmount and keeps weeks, learners and account memories separate', () => {
  const memory = { current: new Map<string, number>() };
  let view = render(<StudioPageTimer memory={memory} scope="learner1:week1" paused={false} />);
  advance(3000); view.unmount(); advance(5000);
  view = render(<StudioPageTimer memory={memory} scope="learner1:week2" paused={false} />);
  expect(clock()).toHaveTextContent('00:00:00'); advance(1000); view.unmount();
  view = render(<StudioPageTimer memory={memory} scope="learner2:week1" paused={false} />);
  expect(clock()).toHaveTextContent('00:00:00'); view.unmount();
  view = render(<StudioPageTimer memory={memory} scope="learner1:week1" paused={false} />);
  expect(clock()).toHaveTextContent('00:00:03'); advance(1000); view.unmount();
  render(<StudioPageTimer memory={{ current: new Map() }} scope="learner1:week1" paused={false} />);
  expect(clock()).toHaveTextContent('00:00:00');
});

it('excludes hidden-tab and pagehide time and safely resumes after pageshow', () => {
  const memory = { current: new Map<string, number>() };
  render(<StudioPageTimer memory={memory} scope="week" paused={false} />);
  advance(2000);
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  act(() => { document.dispatchEvent(new Event('visibilitychange')); });
  advance(10000); expect(clock()).toHaveTextContent('00:00:02');
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  act(() => { document.dispatchEvent(new Event('visibilitychange')); });
  advance(1000); expect(clock()).toHaveTextContent('00:00:03');
  act(() => { window.dispatchEvent(new Event('pagehide')); });
  advance(10000); expect(clock()).toHaveTextContent('00:00:03');
  act(() => { window.dispatchEvent(new Event('pageshow')); });
  advance(1000); expect(clock()).toHaveTextContent('00:00:04');
});

it('starts paused on an activity deep link and does not double-count StrictMode effects', () => {
  const memory = { current: new Map<string, number>() };
  const view = render(<StrictMode><StudioPageTimer memory={memory} scope="week" paused /></StrictMode>);
  advance(10000); expect(clock()).toHaveTextContent('00:00:00');
  view.rerender(<StrictMode><StudioPageTimer memory={memory} scope="week" paused={false} /></StrictMode>);
  advance(3000); expect(clock()).toHaveTextContent('00:00:03');
  view.unmount(); expect(memory.current.get('week')).toBe(3000);
  expect(vi.getTimerCount()).toBe(0);
});

it('restores saved time with fresh page memory after refresh without counting time away', () => {
  let view = render(<StudioPageTimer accountId="account1" memory={{ current: new Map() }} scope="learner1:week1" paused={false} />);
  advance(2500);
  act(() => { window.dispatchEvent(new Event('pagehide')); });
  view.unmount();
  advance(60000);
  view = render(<StudioPageTimer accountId="account1" memory={{ current: new Map() }} scope="learner1:week1" paused={false} />);
  expect(clock()).toHaveTextContent('00:00:02');
  advance(1500);
  view.unmount();
  render(<StudioPageTimer accountId="account1" memory={{ current: new Map() }} scope="learner1:week1" paused />);
  expect(clock()).toHaveTextContent('00:00:04');
  advance(10000);
  expect(clock()).toHaveTextContent('00:00:04');
  expect(screen.queryByText('Display only · not learning hours')).not.toBeInTheDocument();
});

it('checkpoints running time before unmount and keeps stored accounts, learners and weeks separate', () => {
  const memory = { current: new Map<string, number>() };
  const view = render(<StudioPageTimer accountId="account1" memory={memory} scope="learner1:week1" paused={false} />);
  advance(3000);
  expect(localStorage.getItem('studio:page-time:v1:["account1","learner1:week1"]')).toBe('3000');
  view.rerender(<StudioPageTimer accountId="account2" memory={memory} scope="learner1:week1" paused />);
  expect(clock()).toHaveTextContent('00:00:00');
  view.rerender(<StudioPageTimer accountId="account1" memory={memory} scope="learner2:week1" paused />);
  expect(clock()).toHaveTextContent('00:00:00');
  view.rerender(<StudioPageTimer accountId="account1" memory={memory} scope="learner1:week2" paused />);
  expect(clock()).toHaveTextContent('00:00:00');
  view.rerender(<StudioPageTimer accountId="account1" memory={memory} scope="learner1:week1" paused />);
  expect(clock()).toHaveTextContent('00:00:03');
});

it.each(['broken', '-1000', 'Infinity'])('ignores invalid stored time: %s', saved => {
  localStorage.setItem('studio:page-time:v1:["account1","week"]', saved);
  render(<StudioPageTimer accountId="account1" memory={{ current: new Map() }} scope="week" paused={false} />);
  advance(1000);
  expect(clock()).toHaveTextContent('00:00:01');
});

it('keeps counting in memory and explains when browser storage is unavailable', () => {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('Storage disabled'); });
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Storage disabled'); });
  render(<StudioPageTimer accountId="account1" memory={{ current: new Map() }} scope="week" paused={false} />);
  advance(3000);
  expect(clock()).toHaveTextContent('00:00:03');
  expect(screen.getByRole('status')).toHaveTextContent('Page time could not be saved on this device.');
});
