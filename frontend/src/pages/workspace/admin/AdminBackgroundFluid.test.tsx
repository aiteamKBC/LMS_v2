import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { AdminBackgroundFluid } from './AdminBackgroundFluid';

const simulation = vi.hoisted(() => ({ splat: vi.fn(), step: vi.fn(), dispose: vi.fn() }));
vi.mock('./fluidWebGL', () => ({ FluidWebGL: class { splat = simulation.splat; step = simulation.step; dispose = simulation.dispose; } }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

it('starts the decorative trail for mouse movement and leaves content available', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  let renderFrame: ((time: number) => void) | undefined;
  const requestFrame = vi.fn((callback: (time: number) => void) => { renderFrame = callback; return 1; });
  vi.stubGlobal('requestAnimationFrame', requestFrame);
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
  const { container, getByRole } = render(<AdminBackgroundFluid><button>Open</button></AdminBackgroundFluid>);
  vi.spyOn(container.firstElementChild!, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0, width: 800, height: 1200 } as DOMRect);
  const event = new MouseEvent('pointermove', { bubbles: true, clientX: 100, clientY: 80 });
  Object.defineProperty(event, 'pointerType', { value: 'mouse' });
  container.firstElementChild!.dispatchEvent(event);
  expect(requestFrame).toHaveBeenCalledOnce();
  renderFrame!(performance.now());
  expect(simulation.splat).toHaveBeenCalledOnce();
  expect(simulation.step).toHaveBeenCalledOnce();
  expect(getByRole('button', { name: 'Open' })).toBeEnabled();
  cleanup();
  expect(simulation.dispose).toHaveBeenCalledOnce();
});

it('does not start animation when reduced motion is requested', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  const requestFrame = vi.fn();
  vi.stubGlobal('requestAnimationFrame', requestFrame);
  const { container } = render(<AdminBackgroundFluid>Content</AdminBackgroundFluid>);
  container.firstElementChild!.dispatchEvent(new MouseEvent('pointermove', { bubbles: true }));
  expect(requestFrame).not.toHaveBeenCalled();
});

it('keeps other workspaces unwrapped and does not start the effect', () => {
  const matchMedia = vi.fn();
  vi.stubGlobal('matchMedia', matchMedia);
  const { container, getByRole } = render(<AdminBackgroundFluid enabled={false}><button>Continue</button></AdminBackgroundFluid>);
  expect(container.querySelector('canvas')).toBeNull();
  expect(getByRole('button', { name: 'Continue' })).toBeEnabled();
  expect(matchMedia).not.toHaveBeenCalled();
});

it('tracks the hover origin for admin controls and dialogs without affecting other workspaces', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  const { getByRole } = render(<div className="dashboard-theme" data-workspace-role="admin"><aside data-workspace-role="admin" /><AdminBackgroundFluid><button>Admin action</button><button disabled>Disabled</button><input type="submit" value="Save" /><a href="#download" className="rounded-lg border px-3 py-2">Download</a></AdminBackgroundFluid></div>);
  const adminButton = getByRole('button', { name: 'Admin action' });
  const disabledButton = getByRole('button', { name: 'Disabled' });
  const outsideButton = document.createElement('button');
  document.body.appendChild(outsideButton);
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog');
  const dialogButton = document.createElement('button');
  dialog.appendChild(dialogButton);
  document.body.appendChild(dialog);
  const menu = document.createElement('div');
  menu.setAttribute('role', 'group');
  const menuButton = document.createElement('button');
  menu.appendChild(menuButton);
  document.body.appendChild(menu);
  const move = (button: HTMLElement) => {
    vi.spyOn(button, 'getBoundingClientRect').mockReturnValue({ left: 10, top: 20, width: 100, height: 40 } as DOMRect);
    const event = new MouseEvent('pointermove', { bubbles: true, clientX: 35, clientY: 40 });
    Object.defineProperty(event, 'pointerType', { value: 'mouse' });
    button.dispatchEvent(event);
  };
  move(adminButton);
  move(disabledButton);
  move(outsideButton);
  move(dialogButton);
  move(menuButton);
  move(getByRole('button', { name: 'Save' }));
  move(getByRole('link', { name: 'Download' }));
  expect(adminButton.style.getPropertyValue('--admin-button-hover-x')).toBe('25%');
  expect(adminButton.style.getPropertyValue('--admin-button-hover-y')).toBe('50%');
  expect(dialogButton.style.getPropertyValue('--admin-button-hover-x')).toBe('25%');
  expect(menuButton.style.getPropertyValue('--admin-button-hover-x')).toBe('25%');
  expect(getByRole('button', { name: 'Save' }).style.getPropertyValue('--admin-button-hover-x')).toBe('25%');
  expect(getByRole('link', { name: 'Download' }).style.getPropertyValue('--admin-button-hover-x')).toBe('25%');
  expect(disabledButton.style.getPropertyValue('--admin-button-hover-x')).toBe('');
  expect(outsideButton.style.getPropertyValue('--admin-button-hover-x')).toBe('');
  outsideButton.remove();
  dialog.remove();
  menu.remove();
});

it('fills gaps in fast pointer movement without adding extra dye', () => {
  vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  let renderFrame: ((time: number) => void) | undefined;
  vi.stubGlobal('requestAnimationFrame', (callback: (time: number) => void) => { renderFrame = callback; return 1; });
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
  const { container } = render(<AdminBackgroundFluid>Content</AdminBackgroundFluid>);
  const root = container.firstElementChild!;
  vi.spyOn(root, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0, width: 800, height: 1200 } as DOMRect);
  const move = (x: number) => {
    const event = new MouseEvent('pointermove', { bubbles: true, clientX: x, clientY: 80 });
    Object.defineProperty(event, 'pointerType', { value: 'mouse' });
    root.dispatchEvent(event);
  };
  move(100);
  renderFrame!(performance.now());
  simulation.splat.mockClear();
  move(200);
  renderFrame!(performance.now() + 17);
  expect(simulation.splat).toHaveBeenCalledTimes(4);
  expect(simulation.splat.mock.calls.reduce((sum, args) => sum + args[4], 0)).toBe(1);
});

