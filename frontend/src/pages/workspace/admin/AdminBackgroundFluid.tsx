import { useEffect, useRef, type ReactNode } from 'react';
import { FluidWebGL } from './fluidWebGL';

/** A pointer-driven dye simulation behind the Super Admin dashboard. */
export function AdminBackgroundFluid({ children, enabled = true }: { children: ReactNode; enabled?: boolean }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    if (!enabled) return;
    const shell = containerRef.current?.closest('.dashboard-theme[data-workspace-role="admin"]');
    if (!shell?.querySelector(':scope > aside[data-workspace-role="admin"]')) return;

    const updateButtonOrigin = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse' || !(event.target instanceof Element)) return;
      const button = event.target.closest<HTMLElement>('button, [role="button"], input[type="button"], input[type="submit"], input[type="reset"], a[class*="button"], a[class*="btn-"], a.compact-action, a.super-admin-quick-action, a[class*="rounded"][class*="border"][class*="px-"][class*="py-"], .workspace-main a[class*="inline-flex"][class*="bg-primary-"]');
      const portal = button?.closest('[role="dialog"], [role="alertdialog"], body > [role="group"], body > [role="menu"], body > [data-radix-popper-content-wrapper]');
      if (!button || (!shell.contains(button) && !portal)) return;
      if (button.matches(':disabled, [aria-disabled="true"]')) return;
      const bounds = button.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return;
      const x = Math.max(0, Math.min(100, (event.clientX - bounds.left) / bounds.width * 100));
      const y = Math.max(0, Math.min(100, (event.clientY - bounds.top) / bounds.height * 100));
      button.style.setProperty('--admin-button-hover-x', `${x}%`);
      button.style.setProperty('--admin-button-hover-y', `${y}%`);
    };
    document.addEventListener('pointermove', updateButtonOrigin, { passive: true });
    return () => document.removeEventListener('pointermove', updateButtonOrigin);
  }, [enabled]);

  useEffect(() => {
    if (!enabled) return;
    const container = containerRef.current;
    const canvas = canvasRef.current;
    const motion = window.matchMedia?.('(prefers-reduced-motion: no-preference)');
    if (!container || !canvas || !motion) return;

    let fluid: FluidWebGL | null = null;
    let unavailable = false;
    let frame = 0;
    let lastInput = 0;
    let lastFrame = 0;
    let canvasTop = 0;
    let canvasHeight = 0;
    let canvasWidth = 0;
    let previous: { x: number; y: number } | null = null;
    let pending: { x: number; y: number; dx: number; dy: number } | null = null;

    const stop = () => {
      cancelAnimationFrame(frame);
      frame = 0;
      lastFrame = 0;
      fluid?.dispose();
      fluid = null;
      pending = null;
      previous = null;
    };

    const draw = (time: number) => {
      if (!fluid || !motion.matches) { stop(); return; }
      if (pending) {
        const segments = Math.min(4, Math.max(1, Math.ceil(Math.hypot(pending.dx, pending.dy) / 0.02)));
        for (let i = 1; i <= segments; i++) {
          const position = i / segments;
          fluid.splat(
            pending.x - pending.dx * (1 - position),
            pending.y - pending.dy * (1 - position),
            pending.dx / segments,
            pending.dy / segments,
            1 / segments,
          );
        }
        pending = null;
      }
      // Keep simulation speed stable on high-refresh displays and after tab switches.
      if (!lastFrame || time - lastFrame >= 16) {
        fluid.step(lastFrame ? Math.min((time - lastFrame) / 1000, 0.025) : 1 / 60);
        lastFrame = time;
      }
      if (time - lastInput > 10000) { stop(); return; }
      frame = requestAnimationFrame(draw);
    };

    const move = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse' || !motion.matches || unavailable) return;
      const bounds = container.getBoundingClientRect();
      if (bounds.width < 1 || bounds.height < 1) return;
      const nextTop = Math.max(0, Math.min(bounds.height - 1, -bounds.top));
      const nextHeight = Math.min(window.innerHeight, bounds.height - nextTop);
      if (nextHeight < 1) return;
      if (!fluid || Math.abs(nextTop - canvasTop) > canvasHeight * 0.4 || Math.abs(nextHeight - canvasHeight) > 30 || Math.abs(bounds.width - canvasWidth) > 5) {
        canvasTop = nextTop;
        canvasHeight = nextHeight;
        canvasWidth = bounds.width;
        canvas.style.top = `${canvasTop}px`;
        canvas.style.height = `${canvasHeight}px`;
        fluid?.dispose();
        fluid = null;
        try {
          fluid = new FluidWebGL(canvas, bounds.width, canvasHeight);
        } catch (error) {
          unavailable = true;
          console.warn('Admin background effect is unavailable:', error);
          return;
        }
        previous = null;
      }
      const x = (event.clientX - bounds.left) / bounds.width;
      const y = (event.clientY - bounds.top - canvasTop) / canvasHeight;
      const dx = previous ? x - previous.x : 0;
      const dy = previous ? y - previous.y : 0;
      previous = { x, y };
      pending = { x, y, dx: (pending?.dx || 0) + dx, dy: (pending?.dy || 0) + dy };
      lastInput = performance.now();
      if (!frame) frame = requestAnimationFrame(draw);
    };
    const leave = () => { previous = null; };
    const motionChanged = () => { if (!motion.matches) stop(); };
    const contextLost = (event: Event) => { event.preventDefault(); unavailable = true; stop(); };
    container.addEventListener('pointermove', move);
    container.addEventListener('pointerleave', leave);
    canvas.addEventListener('webglcontextlost', contextLost);
    motion.addEventListener('change', motionChanged);
    return () => {
      container.removeEventListener('pointermove', move);
      container.removeEventListener('pointerleave', leave);
      canvas.removeEventListener('webglcontextlost', contextLost);
      motion.removeEventListener('change', motionChanged);
      stop();
    };
  }, [enabled]);

  if (!enabled) return <>{children}</>;
  return <div ref={containerRef} className="super-admin-background-fluid"><canvas ref={canvasRef} className="super-admin-background-fluid__canvas" aria-hidden="true" />{children}</div>;
}
