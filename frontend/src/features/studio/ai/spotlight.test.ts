import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { highlightGuidanceTarget } from './spotlight';

let clear: (() => void) | undefined;
beforeEach(() => {
  vi.useFakeTimers();
  Element.prototype.scrollIntoView = vi.fn();
  document.body.innerHTML = '<button id="first">First</button><input id="second" tabindex="2"><div id="card">Activity</div>';
});
afterEach(() => { clear?.(); document.body.innerHTML = ''; vi.restoreAllMocks(); vi.useRealTimers(); });

it('persists beyond the old timeout, reveals without activating, and preserves keyboard order', () => {
  const target = document.querySelector<HTMLButtonElement>('#first')!, click = vi.fn();
  target.addEventListener('click', click);
  clear = highlightGuidanceTarget(target);
  vi.advanceTimersByTime(15000);
  expect(target).toHaveClass('studio-ai-target');
  expect(target).toHaveFocus();
  expect(target.tabIndex).toBe(0);
  expect(click).not.toHaveBeenCalled();
  target.disabled = true; vi.advanceTimersByTime(100);
  expect(target).toHaveClass('studio-ai-target');
  target.disabled = false;
  expect(target.scrollIntoView).toHaveBeenCalledWith({ behavior: 'instant', block: 'center' });
  expect(document.querySelector('.studio-ai-spotlight')).toHaveAttribute('aria-hidden', 'true');
  clear();
  expect(document.querySelector('.studio-ai-spotlight')).toBeNull();
  expect(target).not.toHaveAttribute('tabindex');
});

it('replaces the old target globally and makes stale cleanup harmless', () => {
  const first = document.querySelector<HTMLElement>('#first')!, second = document.querySelector<HTMLElement>('#second')!;
  const old = highlightGuidanceTarget(first);
  clear = highlightGuidanceTarget(second);
  old();
  expect(first).not.toHaveClass('studio-ai-target');
  expect(second).toHaveClass('studio-ai-target');
  expect(second.tabIndex).toBe(2);
  expect(document.querySelectorAll('.studio-ai-spotlight')).toHaveLength(1);
  clear(); expect(second.tabIndex).toBe(2);
});

it('restores non-control targets and clears detached targets', () => {
  const target = document.querySelector<HTMLElement>('#card')!;
  clear = highlightGuidanceTarget(target);
  vi.advanceTimersByTime(20);
  expect(target).toHaveFocus();
  target.remove(); vi.advanceTimersByTime(20);
  expect(document.querySelector('.studio-ai-spotlight')).toBeNull();
  expect(target).not.toHaveAttribute('tabindex');
});

it('uses an immediate reveal when reduced motion is requested', () => {
  vi.spyOn(window, 'matchMedia').mockReturnValue({ matches: true } as MediaQueryList);
  const target = document.querySelector<HTMLElement>('#first')!;
  clear = highlightGuidanceTarget(target, 'smooth');
  vi.advanceTimersByTime(20);
  expect(target.scrollIntoView).toHaveBeenCalledWith({ behavior: 'instant', block: 'center' });
});
