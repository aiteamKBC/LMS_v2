// Text inputs match :focus-visible even after a pointer click. Track the
// interaction that moved focus so their keyboard indicator can remain useful.
export function installPointerFocus(): () => void {
  const root = document.documentElement;
  let pointerTarget: HTMLElement | null = null;

  const clearTarget = () => {
    pointerTarget?.style.removeProperty('--pointer-focus-border');
    pointerTarget = null;
  };

  const onPointerDown = (event: PointerEvent) => {
    root.dataset.pointerFocus = 'true';
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    const control = target.closest<HTMLElement>('input, textarea, select, button, a, [tabindex]');
    if (control === pointerTarget) return;
    clearTarget();
    if (!control) return;
    pointerTarget = control;
    control.style.setProperty('--pointer-focus-border', getComputedStyle(control).borderColor);
  };

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== 'Tab' && !event.key.startsWith('Arrow')) return;
    delete root.dataset.pointerFocus;
    clearTarget();
  };

  document.addEventListener('pointerdown', onPointerDown, true);
  document.addEventListener('keydown', onKeyDown, true);
  return () => {
    document.removeEventListener('pointerdown', onPointerDown, true);
    document.removeEventListener('keydown', onKeyDown, true);
    delete root.dataset.pointerFocus;
    clearTarget();
  };
}
