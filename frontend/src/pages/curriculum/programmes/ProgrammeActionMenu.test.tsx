// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ProgrammeActionMenu, type ProgrammeAction } from './ProgrammeActionMenu';

afterEach(cleanup);

describe('programme actions', () => {
  it('opens without opening the card, runs the selected action and closes', async () => {
    const user = userEvent.setup();
    const cardClick = vi.fn();
    const select = vi.fn();
    const actions: ProgrammeAction[] = [
      { label: 'Add structure', icon: 'ri-route-line', onSelect: select },
      { label: 'Archive', icon: 'ri-archive-line', onSelect: vi.fn(), disabled: true },
    ];
    render(<div onClick={cardClick}><ProgrammeActionMenu programmeName="Example" actions={actions} /></div>);
    const trigger = screen.getByRole('button', { name: 'Actions for Example' });
    await user.click(trigger);
    expect(trigger.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByRole('menuitem', { name: 'Archive' }).hasAttribute('disabled')).toBe(true);
    expect(cardClick).not.toHaveBeenCalled();
    await user.click(screen.getByRole('menuitem', { name: 'Add structure' }));
    expect(select).toHaveBeenCalledOnce();
    expect(screen.queryByRole('menu')).toBeNull();
    expect(cardClick).not.toHaveBeenCalled();
  });

  it('supports keyboard navigation, Escape and outside dismissal', async () => {
    const user = userEvent.setup();
    render(<><ProgrammeActionMenu programmeName="Example" actions={[
      { label: 'Edit', icon: 'ri-pencil-line', onSelect: vi.fn() },
      { label: 'Archive', icon: 'ri-archive-line', onSelect: vi.fn() },
    ]} /><button>Outside</button></>);
    const trigger = screen.getByRole('button', { name: 'Actions for Example' });
    trigger.focus();
    await user.keyboard('{ArrowDown}');
    expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: 'Edit' }));
    await user.keyboard('{ArrowDown}');
    expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: 'Archive' }));
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).toBeNull();
    expect(document.activeElement).toBe(trigger);
    await user.click(trigger);
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Outside' }));
    expect(screen.queryByRole('menu')).toBeNull();
  });
});
