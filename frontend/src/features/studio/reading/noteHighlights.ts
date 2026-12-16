import { useEffect, useId, type RefObject } from 'react';
import type { ReadingNote, ReadingNoteAnchor } from '@/api/readingWorkspaces';
import { READING_PASSAGE_MAX_LENGTH } from '@/api/readingWorkspaces';
import { READING_HIGHLIGHT_COLOURS } from '@/pages/learner/video-watch/readingAccessibility';

function surfaces(root: HTMLElement, documentUrl?: string) {
  const elements = [...root.querySelectorAll<HTMLElement>('[data-reading-text]')]
    .filter(element => !documentUrl || element.closest<HTMLElement>('[data-reading-document]')?.dataset.readingDocument === documentUrl);
  let textIndex = 0;
  let pdfIndex = 0;
  return elements.map(element => ({ element, key: element.hasAttribute('data-pdf-reading-text')
    ? `pdf:${pdfIndex++}:${element.dataset.readingPage}` : `text:${textIndex++}` }));
}

export function captureNoteSelection(root: HTMLElement | null, documentUrl?: string): { passage: string; anchor: ReadingNoteAnchor } | null {
  const selection = window.getSelection();
  if (!root || !selection?.rangeCount || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  const surface = surfaces(root, documentUrl).find(({ element }) => element.contains(range.commonAncestorContainer));
  if (!surface) return null;
  const raw = range.toString();
  const passage = raw.trim();
  if (!passage || passage.length > READING_PASSAGE_MAX_LENGTH) return null;
  const before = document.createRange();
  before.selectNodeContents(surface.element);
  before.setEnd(range.startContainer, range.startOffset);
  const start = before.toString().length + raw.length - raw.trimStart().length;
  const end = start + passage.length;
  const text = surface.element.textContent ?? '';
  if (text.slice(start, end) !== passage) return null;
  return { passage, anchor: { surface: surface.key, start, end, prefix: text.slice(Math.max(0, start - 48), start), suffix: text.slice(end, end + 48) } };
}

/** No quote searching: repeated passages, changed text and different PDF pages cannot be substituted. */
export function noteHighlightRange(root: HTMLElement, note: ReadingNote, documentUrl?: string): Range | null {
  const anchor = note.anchor;
  if (!anchor || !note.passage) return null;
  if (!Number.isInteger(anchor.start) || !Number.isInteger(anchor.end) || anchor.start < 0 || anchor.end <= anchor.start) return null;
  const surface = surfaces(root, documentUrl).find(item => item.key === anchor.surface)?.element;
  if (!surface || surface.closest('[hidden]')) return null;
  const text = surface.textContent ?? '';
  if (text.slice(anchor.start, anchor.end) !== note.passage
    || text.slice(Math.max(0, anchor.start - 48), anchor.start) !== anchor.prefix
    || text.slice(anchor.end, anchor.end + 48) !== anchor.suffix) return null;
  const walker = document.createTreeWalker(surface, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  let offset = 0;
  let started = false;
  while (walker.nextNode()) {
    const node = walker.currentNode as Text;
    const end = offset + node.length;
    if (!started && anchor.start < end) { range.setStart(node, anchor.start - offset); started = true; }
    if (started && anchor.end <= end) { range.setEnd(node, anchor.end - offset); return range; }
    offset = end;
  }
  return null;
}

/** Paint saved private notes without changing the canonical viewer DOM or its existing highlights. */
export function useNoteHighlights(root: RefObject<HTMLElement | null>, notes: ReadingNote[], enabled: boolean, documentUrl?: string) {
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  useEffect(() => {
    const element = root.current;
    if (!element || !enabled || typeof Highlight === 'undefined' || typeof CSS === 'undefined' || !CSS.highlights) return;
    const colours = Object.entries(READING_HIGHLIGHT_COLOURS);
    const name = (colour: string) => `studio-note-${id}-${colour}`;
    const style = document.createElement('style');
    style.textContent = colours.map(([colour, value]) => `::highlight(${name(colour)}) { background-color: ${value.background}; color: #111827; }`).join('\n');
    document.head.append(style);
    const paint = () => {
      for (const [colour] of colours) {
        const ranges = notes.filter(note => note.colour === colour).flatMap(note => {
          const range = noteHighlightRange(element, note, documentUrl);
          return range ? [range] : [];
        });
        CSS.highlights.set(name(colour), new Highlight(...ranges));
      }
    };
    paint();
    const observer = new MutationObserver(paint);
    observer.observe(element, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['hidden', 'data-reading-page'] });
    return () => { observer.disconnect(); style.remove(); colours.forEach(([colour]) => CSS.highlights.delete(name(colour))); };
  }, [root, notes, enabled, id, documentUrl]);
}
