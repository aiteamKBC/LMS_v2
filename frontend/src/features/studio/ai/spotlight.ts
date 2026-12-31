let clearCurrent: (() => void) | undefined;

/** Presentation only: reveal and frame an existing control, never activate it. */
export function highlightGuidanceTarget(target: HTMLElement, scroll: 'instant' | 'smooth' = 'instant'): () => void {
  clearCurrent?.();
  const original = target.getAttribute('tabindex');
  if (target.tabIndex < 0 && original === null) target.setAttribute('tabindex', '-1');
  target.classList.add('studio-ai-target');
  const ring = document.createElement('div');
  ring.className = 'studio-ai-spotlight';
  ring.style.visibility = 'hidden';
  ring.setAttribute('aria-hidden', 'true');
  const dialog = target.closest('dialog');
  (dialog ?? document.body).append(ring);
  // The top layer escapes overflow/paint containment without changing the target.
  // Manual popovers neither dismiss other popovers nor trap focus.
  if (typeof ring.showPopover === 'function') {
    ring.setAttribute('popover', 'manual');
    ring.showPopover();
  }
  const style = getComputedStyle(target);
  ring.style.borderRadius = style.borderRadius || '12px';
  ring.style.setProperty('--studio-spotlight-green', style.getPropertyValue('--studio-sage-ink').trim() || '#245C46');
  const launcher = document.querySelector<HTMLElement>('.studio-ai-launcher');
  const launcherPosition = launcher ? { left: launcher.style.left, right: launcher.style.right, top: launcher.style.top, bottom: launcher.style.bottom } : null;
  let lastGeometry = '', frame = 0, stopped = false;
  const position = () => {
    if (stopped) return;
    if (!target.isConnected || (dialog && !dialog.open) || target.closest('[hidden], [inert], [aria-hidden="true"]')) {
      clear(); return;
    }
    const box = target.getBoundingClientRect();
    const guide = document.querySelector<HTMLElement>('.studio-ai-guide');
    const width = guide?.offsetWidth ?? 0, height = guide?.offsetHeight ?? 0;
    const geometry = [box.x, box.y, box.width, box.height, width, height, window.innerWidth, window.innerHeight].join(',');
    if (geometry !== lastGeometry) {
      lastGeometry = geometry;
      Object.assign(ring.style, { left: `${box.left}px`, top: `${box.top}px`, width: `${box.width}px`, height: `${box.height}px` });
      ring.style.visibility = box.width && box.height ? 'visible' : 'hidden';
      if (guide) {
        const positions = [[window.innerWidth - width - 16, 80], [16, 80], [16, window.innerHeight - height - 16], [window.innerWidth - width - 16, window.innerHeight - height - 116]];
        const choice = positions.find(([x, y]) => x + width + 12 < box.left || x - 12 > box.right || y + height + 12 < box.top || y - 12 > box.bottom);
        if (choice) Object.assign(guide.style, { left: `${choice[0]}px`, top: `${choice[1]}px`, right: 'auto', bottom: 'auto' });
        if (launcher && launcherPosition) {
          Object.assign(launcher.style, launcherPosition);
          const button = launcher.getBoundingClientRect(), panel = guide.getBoundingClientRect();
          const clearOf = (x: number, y: number, rect: DOMRect) => x + button.width + 12 < rect.left || x - 12 > rect.right || y + button.height + 12 < rect.top || y - 12 > rect.bottom;
          if (!clearOf(button.left, button.top, box)) {
            const corners = [[16, window.innerHeight - button.height - 20], [16, 80], [window.innerWidth - button.width - 20, 80]];
            const corner = corners.find(([x, y]) => clearOf(x, y, box) && clearOf(x, y, panel));
            if (corner) Object.assign(launcher.style, { left: `${corner[0]}px`, top: `${corner[1]}px`, right: 'auto', bottom: 'auto' });
          }
        }
      }
    }
    // Follow nested scrolling, viewport changes and lazy layout without moving
    // the target or repeatedly pulling the learner back to it.
    frame = requestAnimationFrame(position);
  };
  const reveal = () => target.scrollIntoView({
    behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : scroll, block: 'center',
  });
  frame = requestAnimationFrame(() => {
    if (!target.isConnected) { clear(); return; }
    target.focus({ preventScroll: true }); reveal(); position();
  });
  const settle = window.setTimeout(() => {
    if (stopped || !target.isConnected) return;
    const box = target.getBoundingClientRect();
    if (box.top < 0 || box.bottom > window.innerHeight) reveal();
  }, 450);
  const clear = () => {
    if (stopped) return;
    stopped = true;
    cancelAnimationFrame(frame); window.clearTimeout(settle);
    ring.remove(); target.classList.remove('studio-ai-target');
    if (original === null) target.removeAttribute('tabindex'); else target.setAttribute('tabindex', original);
    if (launcher && launcherPosition) Object.assign(launcher.style, launcherPosition);
    if (clearCurrent === clear) clearCurrent = undefined;
  };
  clearCurrent = clear;
  return clear;
}
