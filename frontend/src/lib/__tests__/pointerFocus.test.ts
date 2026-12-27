import { afterEach, describe, expect, it } from 'vitest';
import { installPointerFocus } from '../pointerFocus';

describe('pointer focus modality', () => {
  let cleanup: (() => void) | undefined;
  afterEach(() => {
    cleanup?.();
    document.body.replaceChildren();
  });

  it('removes pointer styling on keyboard navigation and preserves the border snapshot', () => {
    cleanup = installPointerFocus();
    const input = document.createElement('input');
    input.style.borderColor = 'rgb(100, 100, 100)';
    document.body.append(input);

    input.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
    expect(document.documentElement.dataset.pointerFocus).toBe('true');
    expect(input.style.getPropertyValue('--pointer-focus-border')).toBe('rgb(100, 100, 100)');

    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    expect(document.documentElement.dataset.pointerFocus).toBe('true');
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    expect(document.documentElement.dataset.pointerFocus).toBeUndefined();
    expect(input.style.getPropertyValue('--pointer-focus-border')).toBe('');
  });
});
