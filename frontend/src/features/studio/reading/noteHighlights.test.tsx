import { act, cleanup, render, waitFor } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { captureNoteSelection, noteHighlightRange, useNoteHighlights } from './noteHighlights';
import type { ReadingNote } from '@/api/readingWorkspaces';
import type { PDFDocumentProxy } from 'pdfjs-dist';
import { PdfReadingText } from '@/pages/learner/video-watch/PdfReadingText';
import { DEFAULT_READING_PREFERENCES } from '@/pages/learner/video-watch/readingAccessibility';

afterEach(() => { cleanup(); document.body.innerHTML = ''; window.getSelection()?.removeAllRanges(); vi.unstubAllGlobals(); });
function selected(html = '<p>same phrase and same phrase.</p>', start = 16, end = 27) {
  const root = document.createElement('div');
  root.innerHTML = `<div data-reading-text>${html}</div>`;
  document.body.append(root);
  const text = root.querySelector('p')!.firstChild!;
  const range = document.createRange(); range.setStart(text, start); range.setEnd(text, end);
  window.getSelection()!.removeAllRanges(); window.getSelection()!.addRange(range);
  return { root, selection: captureNoteSelection(root)! };
}
it('captures a valid notebook anchor from the actual PDF text view and restores it only on its page', async () => {
  const pdf = { getPage: vi.fn(async () => ({ getTextContent: async () => ({ items: [
    { str: 'same phrase and same phrase.', transform: [1, 0, 0, 1, 0, 100], height: 12, hasEOL: true },
  ] }) })) } as unknown as PDFDocumentProxy;
  const ocrText = new Map<number, string>();
  const page = (pageNumber: number) => <PdfReadingText pdf={pdf} pageNumber={pageNumber} active
    storageKey="synthetic-notebook-pdf-text" ocrText={ocrText} preferences={DEFAULT_READING_PREFERENCES} />;
  const view = render(page(1));
  const paragraph = await view.findByText('same phrase and same phrase.');
  const range = document.createRange();
  range.setStart(paragraph.firstChild!, 16);
  range.setEnd(paragraph.firstChild!, 27);
  window.getSelection()!.addRange(range);
  const selection = captureNoteSelection(view.container)!;
  expect(selection).toEqual({ passage: 'same phrase', anchor: {
    surface: 'pdf:0:1', start: 16, end: 27, prefix: 'same phrase and ', suffix: '.',
  } });
  const saved: ReadingNote = { id: 'n1', text: 'Test note', colour: 'green', ...selection };
  expect(noteHighlightRange(view.container, saved)?.toString()).toBe('same phrase');
  view.rerender(page(2));
  await view.findByText('same phrase and same phrase.');
  expect(noteHighlightRange(view.container, saved)).toBeNull();
  view.rerender(page(1));
  await view.findByText('same phrase and same phrase.');
  expect(noteHighlightRange(view.container, saved)?.startOffset).toBe(16);
});
it('anchors only the chosen occurrence, across inline text without replacing the reading markup', () => {
  const { root, selection } = selected();
  expect(selection.passage).toBe('same phrase');
  const range = noteHighlightRange(root, { id: 'n1', text: 'Note', ...selection });
  expect(range?.startOffset).toBe(16);
  expect(range?.toString()).toBe('same phrase');
  root.querySelector('[data-reading-text]')!.innerHTML = '<p>same phrase and <strong>same</strong> phrase.</p>';
  expect(noteHighlightRange(root, { id: 'n1', text: 'Note', ...selection })?.toString()).toBe('same phrase');
});
it('fails closed for changed surrounding text, missing anchors and a different PDF page', () => {
  const { root, selection } = selected();
  const note = { id: 'n1', text: 'Note', ...selection };
  root.querySelector('p')!.textContent = 'same phrase but same phrase.';
  expect(noteHighlightRange(root, note)).toBeNull();
  expect(noteHighlightRange(root, { id: 'old', text: 'Old', passage: 'same phrase' })).toBeNull();
  root.querySelector('[data-reading-text]')!.setAttribute('data-pdf-reading-text', '');
  root.querySelector('[data-reading-text]')!.setAttribute('data-reading-page', '2');
  expect(noteHighlightRange(root, { ...note, anchor: { ...note.anchor, surface: 'pdf:0:1' } })).toBeNull();
});
it('refuses selections outside the reading or crossing distinct resource surfaces', () => {
  const { root } = selected();
  expect(captureNoteSelection(document.createElement('div'))).toBeNull();
  const other = document.createElement('div'); other.dataset.readingText = ''; other.textContent = 'Other resource'; root.append(other);
  const range = document.createRange(); range.setStart(root.querySelector('p')!.firstChild!, 0); range.setEnd(other.firstChild!, 5);
  window.getSelection()!.removeAllRanges(); window.getSelection()!.addRange(range);
  expect(captureNoteSelection(root)).toBeNull();
});
it('paints saved colours, restores after viewer rerender, recolours/deletes and cleans up on account exit', async () => {
  const registry = new Map<string, Set<Range>>();
  vi.stubGlobal('CSS', { highlights: registry });
  vi.stubGlobal('Highlight', class extends Set<Range> { constructor(...ranges: Range[]) { super(ranges); } });
  const note: ReadingNote = { id: 'n1', text: 'Note', passage: 'phrase', colour: 'green', anchor: { surface: 'text:0', start: 0, end: 6, prefix: '', suffix: '' } };
  function Room({ notes, enabled = true }: { notes: ReadingNote[]; enabled?: boolean }) {
    const root = useRef<HTMLDivElement>(null); useNoteHighlights(root, notes, enabled);
    return <div ref={root}><p data-reading-text>phrase</p></div>;
  }
  const view = render(<Room notes={[note]} />);
  const size = (colour: string) => [...registry].filter(([key]) => key.endsWith(colour)).reduce((sum, [, ranges]) => sum + ranges.size, 0);
  expect(size('green')).toBe(1);
  expect(document.head.textContent).toContain('background-color: #86efac');
  await act(async () => { view.container.querySelector('p')!.textContent = 'changed'; });
  await waitFor(() => expect(size('green')).toBe(0));
  await act(async () => { view.container.querySelector('p')!.textContent = 'phrase'; });
  await waitFor(() => expect(size('green')).toBe(1));
  view.rerender(<Room notes={[{ ...note, colour: 'pink' }]} />);
  expect(size('green')).toBe(0); expect(size('pink')).toBe(1);
  view.rerender(<Room notes={[]} />); expect(size('pink')).toBe(0);
  view.rerender(<Room notes={[note]} enabled={false} />); expect(registry.size).toBe(0);
  view.unmount(); expect(document.head.textContent).not.toContain('studio-note-');
});
