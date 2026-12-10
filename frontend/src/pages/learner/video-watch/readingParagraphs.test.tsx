import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ReadingSurface } from './ReadingSurface';
import { DEFAULT_READING_PREFERENCES } from './readingAccessibility';
import { paragraphReadingHtml, ReadingParagraphContext } from './readingParagraphs';
import { noteHighlightRange } from '@/features/studio/reading/noteHighlights';

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
const parse = (html: string) => { const root = document.createElement('div'); root.innerHTML = html; return root; };

it('keeps authored paragraphs, links, lists, tables and existing marks intact', () => {
  const html = '<h2>Topic</h2><p>First <a href="/reading">link</a>.</p><p><mark data-learner-highlight="true">Saved</mark> passage.</p><ul><li>Item one</li></ul><table><tbody><tr><td>Cell</td></tr></tbody></table>';
  expect(paragraphReadingHtml(html)).toBe(parse(html).innerHTML);
});

it.each([
  'First paragraph.\n\nSecond paragraph.\n\nThird paragraph.',
  Array.from({ length: 10 }, (_, index) => `Sentence ${index} explains the existing topic in detail without changing any of its original wording. `).join(''),
  Array.from({ length: 150 }, (_, index) => `word${index} `).join(''),
])('splits unstructured text into display paragraphs with exactly the same text and offsets', text => {
  const result = parse(paragraphReadingHtml(text));
  expect(result.querySelectorAll('p').length).toBeGreaterThan(1);
  expect(result.textContent).toBe(text);
  expect(paragraphReadingHtml(result.innerHTML)).toBe(result.innerHTML);
  for (const paragraph of [...result.querySelectorAll('p')].slice(0, -1)) expect(paragraph.textContent).toMatch(/\s$/u);
});

it('splits a single long plain paragraph but retains its anchor ID only once', () => {
  const text = 'A complete sentence about risk with enough detail to read comfortably. '.repeat(20);
  const result = parse(paragraphReadingHtml(`<p id="topic">${text}</p>`));
  expect(result.querySelectorAll('p').length).toBeGreaterThan(1);
  expect(result.querySelectorAll('#topic')).toHaveLength(1);
  expect(result.textContent).toBe(text);
});

it('recognizes blank lines encoded as paired breaks without losing inline formatting', () => {
  const html = 'First <strong>passage</strong>.<br><br>Second <em>passage</em>.';
  const result = parse(paragraphReadingHtml(html));
  expect(result.querySelectorAll('p')).toHaveLength(2);
  expect(result.textContent).toBe(parse(html).textContent);
  expect(result.querySelector('strong')).toHaveTextContent('passage');
  expect(result.querySelector('em')).toHaveTextContent('passage');
});

it('preserves the saved note range across generated paragraph boundaries', () => {
  const text = 'First passage.\n\nSecond passage.\n\nThird passage.';
  const root = parse(`<div data-reading-text>${paragraphReadingHtml(text)}</div>`);
  const start = text.indexOf('Second'); const end = start + 'Second passage.'.length;
  const range = noteHighlightRange(root, { id: 'note', text: 'Private note', passage: text.slice(start, end), colour: 'pink', anchor: {
    surface: 'text:0', start, end, prefix: text.slice(Math.max(0, start - 48), start), suffix: text.slice(end, end + 48),
  } });
  expect(range?.toString()).toBe('Second passage.');
});

function reading(html = '<p data-top="20" data-height="100">First <strong>paragraph</strong>.</p><p data-top="140" data-height="80">Second paragraph.</p>', ruler = true, studio = true) {
  return <ReadingParagraphContext.Provider value={studio}><ReadingSurface preferences={{ ...DEFAULT_READING_PREFERENCES, ruler }} label="Test reading">
    <div data-reading-text dangerouslySetInnerHTML={{ __html: html }} />
  </ReadingSurface></ReadingParagraphContext.Provider>;
}
function geometry() {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    const top = Number(this.dataset.top || 0); const height = Number(this.dataset.height || 300);
    return { top, bottom: top + height, height, left: 0, right: 500, width: 500, x: 0, y: top, toJSON: () => ({}) };
  });
}

it('focuses the entire paragraph over nested inline text and advances by paragraph with arrow keys', async () => {
  geometry(); const view = render(reading()); const surface = screen.getByRole('region');
  const ruler = () => surface.querySelector('[data-reading-paragraph-ruler]');
  await waitFor(() => expect(ruler()).toHaveStyle({ top: '20px', height: '100px' }));
  fireEvent.mouseMove(screen.getByText('paragraph'), { clientY: 60 });
  expect(ruler()).toHaveStyle({ top: '20px', height: '100px' });
  fireEvent.keyDown(surface, { key: 'ArrowDown' });
  expect(ruler()).toHaveStyle({ top: '140px', height: '80px' });
  fireEvent.keyDown(surface, { key: 'ArrowUp' });
  expect(ruler()).toHaveStyle({ top: '20px', height: '100px' });
  view.rerender(reading(undefined, false));
  expect(ruler()).toBeNull();
});

it('updates for page visibility, resize and scroll without moving a saved text selection', async () => {
  geometry(); render(reading()); const surface = screen.getByRole('region');
  const first = surface.querySelector('p')!; const second = surface.querySelectorAll('p')[1];
  const selection = window.getSelection()!; const range = document.createRange(); range.selectNodeContents(second); selection.removeAllRanges(); selection.addRange(range);
  await act(async () => { first.hidden = true; });
  await waitFor(() => expect(surface.querySelector('[data-reading-ruler]')).toHaveStyle({ top: '140px', height: '80px' }));
  second.dataset.height = '160'; Object.defineProperty(surface, 'scrollTop', { configurable: true, value: 50 });
  fireEvent.resize(window);
  expect(surface.querySelector('[data-reading-ruler]')).toHaveStyle({ top: '190px', height: '160px' });
  expect(selection.toString()).toBe('Second paragraph.');
});

it('leaves the Tab View line ruler unchanged', () => {
  render(reading(undefined, true, false)); const surface = screen.getByRole('region');
  fireEvent.mouseMove(surface, { clientY: 100 });
  expect(surface.querySelector('[data-reading-ruler]')).toHaveStyle({ top: '82px' });
  expect(surface.querySelector('[data-reading-ruler]')).toHaveClass('h-9');
  expect(surface.querySelector('[data-reading-paragraph-ruler]')).toBeNull();
});
