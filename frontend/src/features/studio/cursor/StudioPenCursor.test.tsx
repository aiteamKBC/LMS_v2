import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { StudioPenCursor } from './StudioPenCursor';

const mock = vi.hoisted(() => ({ load: vi.fn(), events: new Map<string, () => void>(),
  pause: vi.fn(), stop: vi.fn(), segment: vi.fn(), play: vi.fn(), destroy: vi.fn() }));
vi.mock('lottie-web', () => ({ default: { loadAnimation: mock.load } }));
let fine = true, reduced = false, contrast = false;
let frame: ((time: number) => void) | undefined;
let restorePopover: (() => void) | undefined;
const listeners = new Set<() => void>();
function popoverSupport() {
  const shown = new WeakSet<Element>();
  const showDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'showPopover');
  const hideDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'hidePopover');
  const show = vi.fn(function (this: HTMLElement) { shown.add(this); });
  const hide = vi.fn(function (this: HTMLElement) { shown.delete(this); });
  Object.defineProperty(HTMLElement.prototype, 'showPopover', { configurable: true, value: show });
  Object.defineProperty(HTMLElement.prototype, 'hidePopover', { configurable: true, value: hide });
  const matches = Element.prototype.matches;
  vi.spyOn(Element.prototype, 'matches').mockImplementation(function (this: Element, selector: string) {
    return selector === ':popover-open' ? shown.has(this) : matches.call(this, selector);
  });
  restorePopover = () => {
    if (showDescriptor) Object.defineProperty(HTMLElement.prototype, 'showPopover', showDescriptor);
    else Reflect.deleteProperty(HTMLElement.prototype, 'showPopover');
    if (hideDescriptor) Object.defineProperty(HTMLElement.prototype, 'hidePopover', hideDescriptor);
    else Reflect.deleteProperty(HTMLElement.prototype, 'hidePopover');
  };
  return { show, hide };
}
const move = (x = 100, y = 200, pointerType = 'mouse') => {
  fireEvent(document.body, Object.assign(new Event('pointermove', { bubbles: true }), { clientX: x, clientY: y, pointerType }));
  act(() => { const next = frame; frame = undefined; next?.(0); });
};
async function ready() {
  await waitFor(() => expect(mock.load).toHaveBeenCalledOnce());
  await act(async () => mock.events.get('DOMLoaded')?.());
}
beforeEach(() => {
  fine = true; reduced = false; contrast = false; frame = undefined;
  listeners.clear(); mock.events.clear(); vi.clearAllMocks();
  Object.defineProperty(navigator, 'maxTouchPoints', { configurable: true, value: 0 });
  vi.stubGlobal('matchMedia', (query: string) => ({ get matches() {
    return query.includes('reduced-motion') ? reduced : query.includes('forced-colors') ? contrast : fine;
  }, addEventListener: (_: string, fn: () => void) => listeners.add(fn), removeEventListener: (_: string, fn: () => void) => listeners.delete(fn) }));
  vi.stubGlobal('requestAnimationFrame', vi.fn((next: (time: number) => void) => { frame = next; return 1; }));
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}')));
  vi.stubGlobal('Image', class { src = ''; decode() { return Promise.resolve(); } });
  mock.load.mockImplementation(({ container }: { container: HTMLElement }) => {
    const pen = document.createElementNS('http://www.w3.org/2000/svg', 'image');
    pen.setAttribute('width', '545px'); pen.setAttribute('height', '929px');
    Object.assign(pen, { getCTM: () => ({ a: 1, b: 0, c: 0, d: 1, e: 10, f: 20 }) });
    container.append(pen);
    return { addEventListener: (name: string, fn: () => void) => mock.events.set(name, fn),
      pause: mock.pause, setSegment: mock.segment, goToAndStop: mock.stop, playSegments: mock.play, destroy: mock.destroy };
  });
});
afterEach(() => { cleanup(); restorePopover?.(); restorePopover = undefined; vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

it('raises the pen above select options without intercepting selection or reopening on every move', async () => {
  const { show, hide } = popoverSupport();
  const changed = vi.fn();
  const view = render(<><StudioPenCursor /><select aria-label="Recording" onChange={changed}>
    <optgroup label="Linked"><option value="one">First</option><option value="two">Second</option></optgroup>
  </select></>);
  await ready(); move();
  const overlay = document.querySelector('[data-studio-pen-overlay]')!;
  expect(overlay).toHaveAttribute('popover', 'manual');
  expect(show).toHaveBeenCalledOnce();
  const select = document.querySelector('select')!;
  fireEvent.click(select, { detail: 1 });
  expect(show).toHaveBeenCalledTimes(2);
  expect(hide).toHaveBeenCalledOnce();
  const option = select.options[1];
  for (let i = 0; i < 5; i++) {
    fireEvent(option, Object.assign(new Event('pointermove', { bubbles: true }), { pointerType: 'mouse', clientX: 150, clientY: 250 }));
    act(() => { const next = frame; frame = undefined; next?.(0); });
  }
  expect(show).toHaveBeenCalledTimes(3);
  expect(overlay).toHaveStyle({ visibility: 'visible', transform: 'translate3d(150px, 250px, 0)' });
  fireEvent.change(select, { target: { value: 'two' } });
  expect(changed).toHaveBeenCalledOnce();
  expect(select).toHaveValue('two');
  fireEvent.keyDown(select, { key: 'Escape' });
  expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
  expect(overlay.matches(':popover-open')).toBe(false);
  move(); expect(overlay.matches(':popover-open')).toBe(true);
  view.unmount();
  expect(overlay).not.toHaveAttribute('popover');
  expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
});

it('raises the same decorative pen when entering a custom popover menu', async () => {
  const { show } = popoverSupport();
  render(<><StudioPenCursor /><div popover="manual"><button>Menu item</button></div></>);
  await ready(); move();
  fireEvent(document.querySelector('button')!, Object.assign(new Event('pointerover', { bubbles: true }), { pointerType: 'mouse', clientX: 12, clientY: 24 }));
  act(() => frame?.(0));
  expect(show).toHaveBeenCalledTimes(2);
  expect(document.querySelector('[data-studio-pen-overlay]')).toHaveStyle({ visibility: 'visible' });
});

it('anchors the nib after opening a previously display-none popover', async () => {
  popoverSupport();
  render(<StudioPenCursor />);
  await waitFor(() => expect(mock.load).toHaveBeenCalledOnce());
  const overlay = document.querySelector('[data-studio-pen-overlay]')!;
  const pen = overlay.querySelector('image')!;
  Object.assign(pen, { getCTM: () => overlay.matches(':popover-open')
    ? { a: 1, b: 0, c: 0, d: 1, e: 10, f: 20 }
    : { a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 } });
  await ready(); move();
  expect(overlay.firstElementChild).toHaveStyle({ transform: 'translate(-14.933px, -940.311px)' });
  fireEvent.keyDown(document, { key: 'Tab' });
  move();
  expect(overlay.firstElementChild).toHaveStyle({ transform: 'translate(-14.933px, -940.311px)' });
});

it('restores the native pointer if promotion to the top layer fails', async () => {
  const { show } = popoverSupport();
  show.mockImplementation(() => { throw new DOMException('Unavailable', 'InvalidStateError'); });
  render(<StudioPenCursor />); await ready(); move();
  expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
  expect(document.querySelector('[data-studio-pen-overlay]')).toHaveStyle({ visibility: 'hidden' });
});

it('keeps the native pointer while loading, coalesces movement and anchors the original nib', async () => {
  render(<StudioPenCursor />);
  move();
  expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
  await ready();
  expect(document.body).toHaveAttribute('data-studio-pen-cursor');
  const overlay = document.querySelector('[data-studio-pen-overlay]');
  expect(overlay).toHaveAttribute('aria-hidden', 'true');
  expect(overlay?.firstElementChild).toHaveStyle({ transform: 'translate(-14.933px, -940.311px)' });
  for (let n = 0; n < 100; n++) fireEvent(document.body, Object.assign(new Event('pointermove'), { pointerType: 'mouse', clientX: n, clientY: n + 1 }));
  expect(requestAnimationFrame).toHaveBeenCalledTimes(2);
  act(() => frame?.(0));
  expect(overlay).toHaveStyle({ transform: 'translate3d(99px, 100px, 0)' });
  expect(mock.play).not.toHaveBeenCalled();
});
it('plays one short original segment at the exact click, preserves clicks, and returns to rest', async () => {
  const clicked = vi.fn(); render(<><StudioPenCursor /><button onClick={clicked}>Action</button></>);
  await ready(); move();
  fireEvent.click(document.querySelector('button')!, { detail: 1, clientX: 123, clientY: 456 });
  expect(clicked).toHaveBeenCalledOnce();
  expect(mock.play).toHaveBeenCalledWith([0, 38], true);
  expect(document.querySelector('[data-studio-pen-overlay]')).toHaveStyle({ transform: 'translate3d(123px, 456px, 0)' });
  act(() => mock.events.get('complete')?.());
  expect(mock.stop).toHaveBeenLastCalledWith(0, true);
});
it('keeps keyboard activation and reduced motion static, including preference changes', async () => {
  render(<StudioPenCursor />); await ready(); move();
  fireEvent.click(document.body, { detail: 0 }); expect(mock.play).not.toHaveBeenCalled();
  reduced = true; act(() => listeners.forEach(fn => fn()));
  fireEvent.click(document.body, { detail: 1 }); expect(mock.play).not.toHaveBeenCalled();
  expect(document.body).toHaveAttribute('data-studio-pen-cursor');
  fireEvent.keyDown(document, { key: 'Tab' }); expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
});
it.each(['touch', 'coarse', 'contrast'])('retains native cursors and avoids loading for %s', async mode => {
  if (mode === 'touch') Object.defineProperty(navigator, 'maxTouchPoints', { configurable: true, value: 1 });
  if (mode === 'coarse') fine = false;
  if (mode === 'contrast') contrast = true;
  render(<StudioPenCursor />); move(); await act(async () => {});
  expect(mock.load).not.toHaveBeenCalled(); expect(fetch).not.toHaveBeenCalled();
  expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
});
it('restores native drag, embedded surfaces, blur, and route-unmount behaviour', async () => {
  const view = render(<><StudioPenCursor /><iframe title="Embedded content" /></>); await ready(); move();
  fireEvent.dragStart(document.body); expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
  move(); expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
  fireEvent.dragEnd(document.body); move(); expect(document.body).toHaveAttribute('data-studio-pen-cursor');
  fireEvent(document.querySelector('iframe')!, Object.assign(new Event('pointerover'), { pointerType: 'mouse', clientX: 2, clientY: 3 }));
  act(() => frame?.(0)); expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
  move(); fireEvent.blur(window); expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
  move(); view.unmount(); expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
  expect(mock.destroy).toHaveBeenCalledOnce(); expect(listeners.size).toBe(0);
  move(); expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
});
it.each(['data_failed', 'error'])('restores the native cursor on %s', async event => {
  render(<StudioPenCursor />); await ready(); move();
  act(() => mock.events.get(event)?.()); move();
  expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
});
it('keeps native pointer when artwork cannot be fetched', async () => {
  vi.mocked(fetch).mockRejectedValueOnce(new Error('offline'));
  render(<StudioPenCursor />); move(); await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
  await act(async () => {});
  expect(mock.load).not.toHaveBeenCalled(); expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
});
it('keeps native pointer when embedded pen pixels cannot decode', async () => {
  vi.stubGlobal('Image', class { src = ''; decode() { return Promise.reject(new Error('invalid image')); } });
  render(<StudioPenCursor />); await ready(); move();
  expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
});
it('cleans up an unfinished load without a late cursor appearing on another route', async () => {
  let resolve: (response: Response) => void = () => {};
  vi.mocked(fetch).mockReturnValueOnce(new Promise<Response>(done => { resolve = done; }));
  const view = render(<StudioPenCursor />); move(); view.unmount();
  await act(async () => resolve(new Response('{}')));
  expect(mock.load).not.toHaveBeenCalled(); expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
});
it('restores native pointer if the SVG never becomes ready', async () => {
  render(<StudioPenCursor />);
  await waitFor(() => expect(mock.load).toHaveBeenCalledOnce());
  // The timer itself is tested in the browser failure rehearsal; an absent nib
  // must also fail closed if the renderer reports a malformed ready document.
  document.querySelector('[data-studio-pen-overlay] image')?.remove();
  await act(async () => mock.events.get('DOMLoaded')?.()); move();
  expect(document.body).not.toHaveAttribute('data-studio-pen-cursor');
});
