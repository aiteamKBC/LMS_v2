import { useEffect, useRef, useState, type ReactNode } from 'react';
import { readingSurfaceStyle, type ReadingPreferences } from './readingAccessibility';
import styles from './ReadingSurface.module.css';

export function ReadingSurface({ preferences, children, label, className = '' }: {
  preferences: ReadingPreferences; children: ReactNode; label: string; className?: string;
}) {
  const [rulerY, setRulerY] = useState(40);
  const content = useRef<HTMLDivElement>(null);
  const [paragraphs, setParagraphs] = useState<string[]>([]);
  const [position, setPosition] = useState(0);
  useEffect(() => {
    if (!preferences.focusParagraph || !content.current) return;
    const refresh = () => {
      const next = Array.from(content.current?.querySelectorAll<HTMLElement>('[data-reading-text] p,[data-reading-text] li,[data-reading-text] blockquote,[data-reading-text] pre') || [])
        .filter(item => !item.closest('[hidden],[aria-hidden="true"]') && !item.parentElement?.closest('p,li,blockquote,pre'))
        .map(item => item.textContent?.trim() || '').filter(Boolean);
      setParagraphs(previous => JSON.stringify(previous) === JSON.stringify(next) ? previous : next);
    };
    refresh();
    const observer = new MutationObserver(refresh);
    observer.observe(content.current, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['hidden'] });
    return () => observer.disconnect();
  }, [preferences.focusParagraph]);
  const active = Math.min(position, Math.max(0, paragraphs.length - 1));
  return <div role="region" aria-label={label} tabIndex={0}
    className={`${styles.surface} ${className}`} style={readingSurfaceStyle(preferences)}
    onMouseMove={event => {
      if (preferences.ruler) setRulerY(event.clientY - event.currentTarget.getBoundingClientRect().top + event.currentTarget.scrollTop);
    }}
    onPointerMove={event => {
      if (preferences.ruler) setRulerY(event.clientY - event.currentTarget.getBoundingClientRect().top + event.currentTarget.scrollTop);
    }}
    onKeyDown={event => {
      if (!preferences.ruler || event.target !== event.currentTarget || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      const bottom = Math.max(40, event.currentTarget.scrollHeight - 18);
      setRulerY(value => Math.min(bottom, Math.max(18, value + (event.key === 'ArrowDown' ? 24 : -24))));
    }}>
    {preferences.ruler && <span aria-hidden="true" data-reading-ruler
      className="pointer-events-none absolute inset-x-0 z-20 h-9 border-y border-blue-400/50 bg-blue-300/20"
      style={{ top: Math.max(0, rulerY - 18) }} />}
    {preferences.focusParagraph && <section className={styles.paragraphFocus} aria-label="Current paragraph focus">
      <nav aria-label="Paragraph navigation"><span>Paragraph {paragraphs.length ? active + 1 : 0} of {paragraphs.length}</span>
        <button type="button" disabled={active === 0} onClick={() => setPosition(active - 1)}>Previous paragraph</button>
        <button type="button" disabled={active >= paragraphs.length - 1} onClick={() => setPosition(active + 1)}>Next paragraph</button></nav>
      {paragraphs.length ? <p data-reading-focus-text>{paragraphs[active]}</p> : <p>No text paragraphs are available here. Choose the PDF Text reading view when available.</p>}
    </section>}
    <div ref={content} className={preferences.focusParagraph && paragraphs.length ? styles.focusBackground : undefined}>{children}</div>
  </div>;
}
