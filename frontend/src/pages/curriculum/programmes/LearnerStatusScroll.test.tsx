// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { LearnerStatusScroll } from './LearnerStatusScroll';

afterEach(cleanup);

it('drags overflowing statuses without opening them, while preserving clicks and keyboard access', () => {
  const open = vi.fn();
  render(<LearnerStatusScroll label="Learner statuses"><button onClick={open}>Active</button></LearnerStatusScroll>);
  const region = screen.getByRole('region', { name: 'Learner statuses' });
  const button = screen.getByRole('button', { name: 'Active' });
  Object.defineProperties(region, { scrollWidth: { value: 600 }, clientWidth: { value: 200 }, setPointerCapture: { value: vi.fn() } });
  region.scrollLeft = 100;
  const pointer = (type: string, x: number) => {
    const event = new MouseEvent(type, { bubbles: true, button: 0, clientX: x });
    Object.defineProperties(event, { pointerId: { value: 1 }, pointerType: { value: 'mouse' } });
    fireEvent(button, event);
  };
  pointer('pointerdown', 100);
  pointer('pointermove', 60);
  expect(region.scrollLeft).toBe(140);
  pointer('pointerup', 60);
  fireEvent.click(button, { detail: 1 });
  expect(open).not.toHaveBeenCalled();
  pointer('pointerdown', 60);
  pointer('pointerup', 60);
  fireEvent.click(button, { detail: 1 });
  expect(open).toHaveBeenCalledTimes(1);
  region.focus();
  expect(document.activeElement).toBe(region);
  fireEvent.click(button, { detail: 0 });
  expect(open).toHaveBeenCalledTimes(2);
});
