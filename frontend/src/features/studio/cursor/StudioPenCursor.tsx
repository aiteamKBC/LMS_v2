import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import type { AnimationItem } from 'lottie-web';
import './studioPenCursor.css';

// Original image_0 nib/anchor in the supplied, unmodified Lottie composition.
const nib = { x: 4.933, y: 920.311 };
const canvasSize = 1200 * 30 / 929; // Original pen image is 929px tall: render at 30px.

/** Mounted only by StudioLayout. Movement updates DOM transforms, never React state. */
export function StudioPenCursor() {
  const pointer = useRef<HTMLDivElement>(null);
  const artwork = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const overlay = pointer.current, host = artwork.current;
    if (!overlay || !host || !window.matchMedia) return;
    const fine = matchMedia('(hover: hover) and (pointer: fine)');
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const contrast = matchMedia('(forced-colors: active)');
    const abort = new AbortController();
    let animation: AnimationItem | undefined, pen: SVGImageElement | null = null;
    let disposed = false, failed = false, ready = false, loading = false, inside = false, dragging = false;
    let x = 0, y = 0, frame = 0, timeout = 0;
    const topLayer = typeof overlay.showPopover === 'function';
    if (topLayer) overlay.setAttribute('popover', 'manual');
    let surface: Element | null = null, raisePending = false;
    const supported = () => fine.matches && !contrast.matches && navigator.maxTouchPoints === 0;
    const hide = () => {
      overlay.style.visibility = 'hidden';
      document.body.removeAttribute('data-studio-pen-cursor');
      if (topLayer && overlay.matches(':popover-open')) overlay.hidePopover();
    };
    const show = () => {
      if (!ready || failed || !inside || dragging || !supported() || document.hidden || document.fullscreenElement) return hide();
      if (topLayer) {
        try {
          // A select picker or another popover can open above an existing pen.
          // Reinsert only at that boundary, never on every pointer movement.
          if (raisePending && overlay.matches(':popover-open')) overlay.hidePopover();
          if (!overlay.matches(':popover-open')) {
            overlay.showPopover();
            // A closed popover is display:none; SVG matrices become valid only
            // after it is shown. Re-anchor before revealing the pen.
            if (!alignNib()) return fallback();
          }
          raisePending = false;
        } catch { return fallback(); }
      }
      overlay.style.visibility = 'visible';
      document.body.setAttribute('data-studio-pen-cursor', '');
    };
    const fallback = () => {
      failed = true;
      ready = false;
      window.clearTimeout(timeout);
      animation?.pause();
      hide();
    };
    const alignNib = () => {
      // getCTM is local to the root SVG viewport, independent of pointer movement.
      // Counteract the asset's animated translation so its nib stays at the click.
      const matrix = pen?.getCTM();
      if (!matrix) return false;
      const px = matrix.a * nib.x + matrix.c * nib.y + matrix.e;
      const py = matrix.b * nib.x + matrix.d * nib.y + matrix.f;
      if (!Number.isFinite(px) || !Number.isFinite(py)) return false;
      host.style.transform = `translate(${-px}px, ${-py}px)`;
      return true;
    };
    const rest = () => {
      animation?.setSegment(0, 210);
      animation?.goToAndStop(0, true);
    };
    const load = async () => {
      if (loading || failed || disposed || !supported()) return;
      loading = true;
      timeout = window.setTimeout(fallback, 8000);
      try {
        // Reuse the installed engine behind lottie-react; no new dependency.
        const [engine, response] = await Promise.all([
          import('lottie-web'), fetch('/assets/studio/writing-pen.json', { signal: abort.signal }),
        ]);
        if (!response.ok) throw new Error('Cursor artwork unavailable');
        const animationData: unknown = await response.json();
        if (disposed || failed) return;
        animation = engine.default.loadAnimation({ container: host, renderer: 'svg', loop: false,
          autoplay: false, animationData, rendererSettings: { progressiveLoad: false, focusable: false } });
        animation.addEventListener('data_failed', fallback);
        animation.addEventListener('error', fallback);
        animation.addEventListener('drawnFrame', () => { if (ready && !alignNib()) fallback(); });
        animation.addEventListener('complete', rest);
        animation.addEventListener('DOMLoaded', () => {
          if (disposed || failed) return;
          pen = [...host.querySelectorAll<SVGImageElement>('image')].find(image =>
            Number.parseFloat(image.getAttribute('width') ?? '') === 545
            && Number.parseFloat(image.getAttribute('height') ?? '') === 929) ?? null;
          rest();
          if (!pen || !alignNib()) return fallback();
          // SVG nodes can exist even when an embedded image failed to decode.
          const decoded = new Image();
          decoded.src = pen.getAttribute('href') ?? pen.getAttributeNS('http://www.w3.org/1999/xlink', 'href') ?? '';
          void decoded.decode().then(() => {
            if (disposed || failed) return;
            window.clearTimeout(timeout);
            ready = true;
            show();
          }).catch(() => { if (!disposed) fallback(); });
        });
      } catch {
        // A decorative cursor must never leave the user without a native pointer.
        if (!disposed) fallback();
      }
    };
    const move = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse') { inside = false; hide(); return; }
      const target = event.target instanceof Element ? event.target : null;
      // Native top-layer dialogs/embedded documents own their own cursor surface.
      inside = !target?.closest('iframe, object, embed, dialog[open]');
      const nextSurface = target?.closest('option, optgroup')?.closest('select') ?? target?.closest('[popover]') ?? null;
      if (nextSurface !== surface) { surface = nextSurface; raisePending = !!surface; }
      x = event.clientX; y = event.clientY;
      if (!frame) frame = requestAnimationFrame(() => {
        frame = 0;
        overlay.style.transform = `translate3d(${x}px, ${y}px, 0)`;
        show();
      });
    };
    const click = (event: MouseEvent) => {
      if (event.target instanceof Element && event.target.closest('select, [popovertarget]')) {
        raisePending = true;
        show();
      }
      if (!ready || failed || !inside || !supported() || event.detail === 0 || event.button !== 0 || reduced.matches) return;
      // Use the click's exact coordinates even if a move is still queued.
      x = event.clientX; y = event.clientY;
      overlay.style.transform = `translate3d(${x}px, ${y}px, 0)`;
      animation?.playSegments([0, 38], true);
    };
    const leave = () => { inside = false; surface = null; rest(); hide(); };
    const out = (event: PointerEvent) => { if (!event.relatedTarget) leave(); };
    const dragStart = () => { dragging = true; leave(); };
    const dragEnd = () => { dragging = false; };
    const preferences = () => { if (reduced.matches) rest(); show(); void load(); };
    const visibility = () => { if (document.hidden) leave(); };
    const options = { passive: true, capture: true };
    document.addEventListener('pointermove', move, options);
    document.addEventListener('pointerover', move, options);
    document.addEventListener('pointerout', out, options);
    document.addEventListener('click', click, options);
    document.addEventListener('keydown', leave, options);
    document.addEventListener('dragstart', dragStart, options);
    document.addEventListener('dragend', dragEnd, options);
    document.addEventListener('visibilitychange', visibility);
    document.addEventListener('fullscreenchange', leave);
    window.addEventListener('blur', leave);
    for (const query of [fine, reduced, contrast]) query.addEventListener('change', preferences);
    void load();
    return () => {
      disposed = true;
      abort.abort();
      cancelAnimationFrame(frame);
      window.clearTimeout(timeout);
      hide();
      overlay.removeAttribute('popover');
      document.removeEventListener('pointermove', move, options);
      document.removeEventListener('pointerover', move, options);
      document.removeEventListener('pointerout', out, options);
      document.removeEventListener('click', click, options);
      document.removeEventListener('keydown', leave, options);
      document.removeEventListener('dragstart', dragStart, options);
      document.removeEventListener('dragend', dragEnd, options);
      document.removeEventListener('visibilitychange', visibility);
      document.removeEventListener('fullscreenchange', leave);
      window.removeEventListener('blur', leave);
      for (const query of [fine, reduced, contrast]) query.removeEventListener('change', preferences);
      animation?.destroy();
    };
  }, []);
  return createPortal(<div ref={pointer} data-studio-pen-overlay aria-hidden="true" className="studio-pen-overlay">
    <div ref={artwork} style={{ width: canvasSize, height: canvasSize }} />
  </div>, document.body);
}
