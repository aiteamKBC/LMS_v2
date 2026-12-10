import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { readingSurfaceStyle, type ReadingPreferences } from './readingAccessibility';
import { readingParagraphElements } from './readingParagraphs';
import styles from './ReadingSurface.module.css';

export function ParagraphReadingSurface({ preferences, children, label, className = '' }: {
  preferences: ReadingPreferences; children: ReactNode; label: string; className?: string;
}) {
  const root = useRef<HTMLDivElement>(null);
  const active = useRef<HTMLElement | null>(null);
  const [box, setBox] = useState<{ top: number; height: number } | null>(null);
  const paint = useCallback((paragraph?: HTMLElement) => {
    const surface = root.current;
    if (!surface) return;
    const paragraphs = readingParagraphElements(surface);
    active.current = paragraph ?? (active.current && paragraphs.includes(active.current) ? active.current : paragraphs[0] ?? null);
    if (!active.current) { setBox(null); return; }
    const rect = active.current.getBoundingClientRect();
    const top = rect.top - surface.getBoundingClientRect().top + surface.scrollTop - surface.clientTop;
    setBox(previous => previous?.top === top && previous.height === rect.height ? previous : { top, height: rect.height });
  }, []);
  useEffect(() => {
    const surface = root.current;
    if (!surface || !preferences.ruler) { setBox(null); return; }
    const update = () => paint();
    update();
    const mutations = new MutationObserver(update);
    mutations.observe(surface, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['hidden', 'data-reading-page'] });
    const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update);
    resize?.observe(surface);
    window.addEventListener('resize', update);
    return () => { mutations.disconnect(); resize?.disconnect(); window.removeEventListener('resize', update); };
  }, [paint, preferences.ruler, preferences.font, preferences.fontSize, preferences.lineHeight, preferences.letterSpacing]);
  const point = (clientY: number, target: EventTarget) => {
    if (!preferences.ruler || !root.current || !(target instanceof Element) || target.closest('button,input,select,textarea')) return;
    const paragraphs = readingParagraphElements(root.current);
    const paragraph = paragraphs.find(element => element.contains(target))
      ?? paragraphs.find(element => { const rect = element.getBoundingClientRect(); return clientY >= rect.top && clientY <= rect.bottom; });
    if (paragraph) paint(paragraph);
  };
  return <div ref={root} role="region" aria-label={label} tabIndex={0}
    data-reading-surface data-reading-colour-mode={preferences.colourMode}
    className={`${styles.surface} ${styles.paragraphs} ${className}`} style={readingSurfaceStyle(preferences)}
    onMouseMove={event => point(event.clientY, event.target)} onPointerMove={event => point(event.clientY, event.target)}
    onPointerDown={event => point(event.clientY, event.target)}
    onKeyDown={event => {
      if (!preferences.ruler || event.target !== event.currentTarget || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      const paragraphs = readingParagraphElements(event.currentTarget);
      const index = active.current ? paragraphs.indexOf(active.current) : 0;
      const paragraph = paragraphs[Math.min(paragraphs.length - 1, Math.max(0, index + (event.key === 'ArrowDown' ? 1 : -1)))];
      if (paragraph) { paragraph.scrollIntoView?.({ block: 'nearest' }); paint(paragraph); }
    }}>
    {preferences.ruler && box && <span aria-hidden="true" data-reading-ruler data-reading-paragraph-ruler
      className="pointer-events-none absolute inset-x-0 z-20 border-y border-blue-400/50 bg-blue-300/20"
      style={{ top: Math.max(0, box.top), height: box.height }} />}
    {children}
  </div>;
}
