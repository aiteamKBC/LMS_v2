import { accountReadingStorageKey } from './useReadingPreferences';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { JourneyComponent } from '@/utils/learnerJourney';
import type { ModuleCatalogueItem } from '@/pages/curriculum/module-builder/moduleAuthoringData';
import { LearnerPreview } from '@/pages/curriculum/module-builder/LearnerPreview';
import { ComponentBody } from './page';
import { extractScannedPage } from './readingOcr';
import { ReadingParagraphContext } from './readingParagraphs';

vi.mock('./readingOcr', () => ({ extractScannedPage: vi.fn() }));

const pdfText = vi.hoisted(() => vi.fn());
vi.mock('pdfjs-dist', () => ({
  GlobalWorkerOptions: {},
  getDocument: () => ({ promise: Promise.resolve({
    numPages: 2, cleanup: vi.fn(),
    getPage: async (page: number) => ({
      getViewport: () => ({ width: 600, height: 800 }),
      render: () => ({ cancel: vi.fn(), promise: Promise.resolve() }),
      getTextContent: () => pdfText(page),
    }),
  }) }),
}));
vi.mock('mammoth/mammoth.browser', () => ({ convertToHtml: async () => ({ value: '<p>Uploaded reading text.</p>' }) }));

const textContent = (text: string) => ({ items: [{ str: text, transform: [12, 0, 0, 12, 0, 700], height: 12, hasEOL: true }] });
beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal('fetch', vi.fn(async () => new Response(new Uint8Array([1]), { status: 200 })));
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ clearRect: vi.fn() } as unknown as CanvasRenderingContext2D);
  pdfText.mockImplementation(async (page: number) => textContent(`Page ${page} reading text.`));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

function reading(overrides: Partial<JourneyComponent> = {}) {
  return <ComponentBody component={{ componentId: 'TOOLS', type: 'reading', contentHtml: '<p>First <strong>important</strong> paragraph.</p><p>Second paragraph.</p>', ...overrides } as JourneyComponent}
    contentKind="reading" parsed={null} title="Reading" onDuration={vi.fn()} onProgress={vi.fn()}
    onPlayingChange={vi.fn()} onEnded={vi.fn()} onUnsupported={vi.fn()} />;
}
function selectNodeContents(node: Node) {
  const range = document.createRange();
  range.selectNodeContents(node);
  window.getSelection()!.removeAllRanges();
  window.getSelection()!.addRange(range);
}

it('uses Studio paragraph focus for PDF text while retaining the original PDF line ruler', async () => {
  render(<ReadingParagraphContext.Provider value>{reading({ contentHtml: '', resourceUrl: '/studio.pdf' })}</ReadingParagraphContext.Provider>);
  fireEvent.click(screen.getByRole('button', { name: 'Reading ruler' }));
  const original = await screen.findByRole('region', { name: 'Original PDF page' });
  expect(original.querySelector('[data-reading-ruler]')).toHaveClass('h-9');
  fireEvent.click(screen.getByRole('button', { name: 'Text reading view' }));
  const text = await screen.findByRole('region', { name: 'PDF text, page 1' });
  await waitFor(() => expect(text.querySelector('[data-reading-paragraph-ruler]')).not.toBeNull());
  expect(text).toHaveTextContent('Page 1 reading text.');
});

it.each(['txt', 'docx'])('passes Studio paragraph focus through uploaded %s reading', async extension => {
  vi.mocked(fetch).mockResolvedValue(new Response('Uploaded reading text.'));
  render(<ReadingParagraphContext.Provider value>{reading({ contentHtml: '', resourceUrl: `/studio.${extension}` })}</ReadingParagraphContext.Provider>);
  fireEvent.click(screen.getByRole('button', { name: 'Reading ruler' }));
  const text = await screen.findByRole('region', { name: 'Reading attachment text' });
  await waitFor(() => expect(text.querySelector('[data-reading-paragraph-ruler]')).not.toBeNull());
  expect(text).toHaveTextContent('Uploaded reading text.');
});
function selectText(root: HTMLElement) {
  selectNodeContents(root);
  fireEvent.mouseDown(screen.getByRole('button', { name: 'Highlight selection' }));
  fireEvent.click(screen.getByRole('button', { name: 'Highlight selection' }));
}
function changePreferences() {
  fireEvent.click(screen.getByRole('button', { name: 'Increase text size' }));
  fireEvent.change(screen.getByLabelText('Reading font'), { target: { value: 'sans' } });
  fireEvent.change(screen.getByLabelText('Reading colour mode'), { target: { value: 'cream' } });
  fireEvent.click(screen.getByRole('button', { name: 'Spacing' }));
  fireEvent.click(screen.getByRole('button', { name: 'Letter gap' }));
  fireEvent.click(screen.getByRole('button', { name: 'Reading ruler' }));
}
function expectPreferences(surface: HTMLElement) {
  expect(surface).toHaveStyle({ fontSize: '18px', fontFamily: 'Arial, Helvetica, sans-serif', backgroundColor: '#fff7dc', lineHeight: '1.9', letterSpacing: '0.05em' });
  expect(surface.querySelector('[data-reading-ruler]')).not.toBeNull();
}

it('updates, saves and restores every display preference for authored reading text', () => {
  const view = render(reading());
  changePreferences();
  expectPreferences(screen.getByRole('region', { name: 'Reading text' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
  view.unmount();
  render(reading());
  expectPreferences(screen.getByRole('region', { name: 'Reading text' }));
  fireEvent.click(screen.getByRole('button', { name: 'Decrease text size' }));
  expect(screen.getByRole('region', { name: 'Reading text' })).toHaveStyle({ fontSize: '16px' });
  for (const colour of ['dark', 'monochrome', 'paper']) fireEvent.change(screen.getByLabelText('Reading colour mode'), { target: { value: colour } });
  expect(screen.getByRole('region', { name: 'Reading text' })).toHaveStyle({ backgroundColor: '#fff', color: '#1f2937' });
});

it('keeps the reading tools visible while the material scrolls', () => {
  render(reading());
  expect(screen.getByLabelText('Reading accessibility tools')).toHaveClass('sticky', 'top-0', 'z-30');
});

it('offers yellow, green and pink highlight colours', () => {
  render(reading());
  const colour = screen.getByLabelText('Highlight colour') as HTMLSelectElement;
  expect(colour.value).toBe('yellow');

  fireEvent.change(colour, { target: { value: 'green' } });
  expect(colour.value).toBe('green');
  const content = screen.getByRole('region', { name: 'Reading text' }).querySelector('[data-reading-text]') as HTMLElement;
  selectText(content);
  expect(content.querySelector('mark')?.style.getPropertyValue('--reading-highlight-color')).toBe('#86efac');

  fireEvent.change(colour, { target: { value: 'pink' } });
  expect(colour.value).toBe('pink');
});

it('paginates long authored reading without splitting the reading blocks', () => {
  const contentHtml = Array.from({ length: 8 }, (_, index) => `<p>Paragraph ${index + 1}. ${'Long reading content '.repeat(300)}</p>`).join('');
  render(reading({ contentHtml }));

  expect(screen.getByRole('navigation', { name: 'Reading pages' })).toBeVisible();
  expect(screen.getByText('Page 1 of 8')).toBeVisible();
  expect(screen.getByText('Paragraph 1.', { exact: false })).toBeVisible();
  expect(screen.getByText('Paragraph 8.', { exact: false })).not.toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
  expect(screen.getByText('Page 2 of 8')).toBeVisible();
  expect(screen.getByText('Paragraph 1.', { exact: false })).not.toBeVisible();
  expect(screen.getByText('Paragraph 2.', { exact: false })).toBeVisible();
});

it('keeps the ruler relative to the reading area when the pointer moves over nested content', () => {
  render(reading());
  fireEvent.click(screen.getByRole('button', { name: 'Reading ruler' }));
  const surface = screen.getByRole('region', { name: 'Reading text' });
  const ruler = surface.querySelector('[data-reading-ruler]')!;
  expect(ruler).toBeVisible();
  vi.spyOn(surface, 'getBoundingClientRect').mockReturnValue({ top: 100 } as DOMRect);
  fireEvent.mouseMove(screen.getByText('important'), { clientY: 200 });
  expect(ruler).toHaveStyle({ top: '82px' });
  Object.defineProperty(surface, 'scrollHeight', { configurable: true, value: 1000 });
  fireEvent.keyDown(surface, { key: 'ArrowDown' });
  expect(ruler).toHaveStyle({ top: '106px' });
  fireEvent.click(screen.getByRole('button', { name: 'Reading ruler' }));
  expect(surface.querySelector('[data-reading-ruler]')).toBeNull();
});

it('highlights across paragraphs without breaking their structure, and clears only the selected mark', () => {
  const view = render(reading());
  const content = screen.getByRole('region', { name: 'Reading text' }).querySelector('[data-reading-text]') as HTMLElement;
  selectText(content);
  expect(content.querySelectorAll('p')).toHaveLength(2);
  expect(content.querySelector('strong mark')).toHaveTextContent('important');
  expect(content.querySelector('mark p')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
  view.unmount();
  render(reading());
  expect(screen.getByRole('region', { name: 'Reading text' }).querySelectorAll('mark')).toHaveLength(4);
  const restoredContent = screen.getByRole('region', { name: 'Reading text' }).querySelector('[data-reading-text]') as HTMLElement;
  const firstMark = restoredContent.querySelector('mark')!;
  selectNodeContents(firstMark);
  fireEvent.mouseDown(screen.getByRole('button', { name: 'Clear selected highlight' }));
  fireEvent.click(screen.getByRole('button', { name: 'Clear selected highlight' }));
  expect(restoredContent.querySelectorAll('mark')).toHaveLength(3);
});

it('does not carry text or preferences into a different activity in the same mounted viewer', () => {
  const view = render(reading());
  changePreferences();
  view.rerender(reading({ componentId: 'OTHER', contentHtml: '<p>Other activity.</p>' }));
  expect(screen.queryByText('important')).not.toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Reading text' })).toHaveStyle({ fontSize: '16px' });
});

it('applies all preferences to PDF text and retains independent page highlights across view changes and reload', async () => {
  const view = render(reading({ contentHtml: '', resourceUrl: '/book.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  const surface = await screen.findByRole('region', { name: 'PDF text, page 1' });
  changePreferences();
  expectPreferences(surface);
  selectText(surface.querySelector('[data-reading-text]') as HTMLElement);
  fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
  const next = await screen.findByRole('region', { name: 'PDF text, page 2' });
  expect(next.querySelector('mark')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Original PDF' }));
  expect(screen.getByRole('region', { name: 'Original PDF page' }).querySelector('canvas')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Previous page' }));
  fireEvent.click(screen.getByRole('button', { name: 'Text reading view' }));
  expect((await screen.findByRole('region', { name: 'PDF text, page 1' })).querySelector('mark')).toHaveTextContent('Page 1 reading text.');
  fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
  view.unmount();
  render(reading({ contentHtml: '', resourceUrl: '/book.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  const restored = await screen.findByRole('region', { name: 'PDF text, page 1' });
  expectPreferences(restored);
  expect(restored.querySelector('mark')).not.toBeNull();
  selectNodeContents(restored.querySelector('mark')!);
  fireEvent.mouseDown(screen.getByRole('button', { name: 'Clear selected highlight' }));
  fireEvent.click(screen.getByRole('button', { name: 'Clear selected highlight' }));
  expect(restored.querySelector('mark')).toBeNull();
});

it.each(['extra', 'linked'])('passes preferences to %s PDF attachments', async kind => {
  render(reading({ contentHtml: kind === 'linked' ? '<a href="/extra.pdf">Extra PDF</a>' : '<p>Reading</p>',
    files: kind === 'extra' ? [{ url: '/extra.pdf', fileName: 'Extra.pdf', contentType: 'application/pdf', size: 1 }] : undefined,
  }));
  changePreferences();
  if (kind === 'linked') fireEvent.click(screen.getByRole('button', { name: 'Preview file: Extra PDF' }));
  expectPreferences(await screen.findByRole('region', { name: 'Original PDF page' }));
  fireEvent.click(screen.getByRole('button', { name: 'Text reading view' }));
  expectPreferences(await screen.findByRole('region', { name: 'PDF text, page 1' }));
});

it.each(['txt', 'docx'])('applies and saves reading tools on uploaded %s text too', async extension => {
  vi.mocked(fetch).mockResolvedValue(new Response('Uploaded reading text.'));
  const view = render(reading({ contentHtml: '', resourceUrl: `/notes.${extension}` }));
  const surface = await screen.findByRole('region', { name: 'Reading attachment text' });
  changePreferences();
  expectPreferences(surface);
  selectText(surface.querySelector('[data-reading-text]') as HTMLElement);
  expect(surface.querySelector('mark')).toHaveTextContent('Uploaded reading text.');
  fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
  view.unmount();
  vi.mocked(fetch).mockResolvedValue(new Response('Uploaded reading text.'));
  render(reading({ contentHtml: '', resourceUrl: `/notes.${extension}` }));
  const restored = await screen.findByRole('region', { name: 'Reading attachment text' });
  expectPreferences(restored);
  expect(restored.querySelector('mark')).toHaveTextContent('Uploaded reading text.');
  selectNodeContents(restored.querySelector('mark')!);
  fireEvent.mouseDown(screen.getByRole('button', { name: 'Clear selected highlight' }));
  fireEvent.click(screen.getByRole('button', { name: 'Clear selected highlight' }));
  expect(restored.querySelector('mark')).toBeNull();
});

it('reads a PDF page once when its extracted text is also visible', async () => {
  const speak = vi.fn();
  vi.stubGlobal('speechSynthesis', { speak, cancel: vi.fn() });
  vi.stubGlobal('SpeechSynthesisUtterance', class { text: string; constructor(text: string) { this.text = text; } });
  render(reading({ contentHtml: '', resourceUrl: '/spoken.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  await screen.findByRole('region', { name: 'PDF text, page 1' });
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Read aloud' })));
  expect(speak).toHaveBeenCalledOnce();
  expect(speak.mock.calls[0][0].text).toBe('Page 1 reading text.');
  await act(async () => speak.mock.calls[0][0].onend());
  expect(screen.getByRole('button', { name: 'Read aloud' })).toHaveAttribute('aria-pressed', 'false');
});

it('automatically extracts a scanned PDF page for the main Read aloud control', async () => {
  const speak = vi.fn();
  vi.stubGlobal('speechSynthesis', { speak, cancel: vi.fn() });
  vi.stubGlobal('SpeechSynthesisUtterance', class { text: string; constructor(text: string) { this.text = text; } });
  pdfText.mockResolvedValue({ items: [] });
  vi.mocked(extractScannedPage).mockResolvedValue('Scanned page text for narration.');

  render(reading({ contentHtml: '', resourceUrl: '/scanned.pdf' }));
  await screen.findByRole('region', { name: 'Original PDF page' });
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Read aloud' })));

  await waitFor(() => expect(extractScannedPage).toHaveBeenCalledWith(
    expect.anything(), 1, expect.any(AbortSignal),
  ));
  await waitFor(() => expect(speak).toHaveBeenCalledOnce());
  expect(speak.mock.calls[0][0].text).toBe('Scanned page text for narration.');
});

it('keeps authored reading narration working when a PDF OCR attempt fails', async () => {
  const speak = vi.fn();
  vi.stubGlobal('speechSynthesis', { speak, cancel: vi.fn() });
  vi.stubGlobal('SpeechSynthesisUtterance', class { text: string; constructor(text: string) { this.text = text; } });
  pdfText.mockResolvedValue({ items: [] });
  vi.mocked(extractScannedPage).mockRejectedValue(new Error('OCR unavailable'));

  render(reading({ resourceUrl: '/unreadable.pdf' }));
  await screen.findByRole('region', { name: 'Original PDF page' });
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Read aloud' })));

  await waitFor(() => expect(speak).toHaveBeenCalledOnce());
  expect(speak.mock.calls[0][0].text).toContain('First important paragraph.');
});

it('keeps two documents on the same page number isolated when saving PDF text highlights', async () => {
  let finishSecond!: (response: Response) => void;
  const second = new Promise<Response>(resolve => { finishSecond = resolve; });
  vi.mocked(fetch).mockImplementation(async input => String(input).includes('second') ? second : new Response(new Uint8Array([1])));
  const activity = reading({ contentHtml: '', resourceUrl: '/first.pdf', files: [
    { url: '/first.pdf', fileName: 'First.pdf', contentType: 'application/pdf', size: 1 },
    { url: '/second.pdf', fileName: 'Second.pdf', contentType: 'application/pdf', size: 1 },
  ] });
  render(activity);
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  const first = await screen.findByRole('region', { name: 'PDF text, page 1' });
  selectText(first.querySelector('[data-reading-text]') as HTMLElement);
  await act(async () => finishSecond(new Response(new Uint8Array([1]))));
  const views = await screen.findAllByRole('button', { name: 'Text reading view' });
  fireEvent.click(views[1]);
  await waitFor(() => expect(screen.getAllByRole('region', { name: 'PDF text, page 1' })).toHaveLength(2));
  expect(screen.getAllByRole('region', { name: 'PDF text, page 1' })[1].querySelector('mark')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
  expect(localStorage.getItem(accountReadingStorageKey(501, 'TOOLS:/first.pdf', 'pdf-text-highlights'))).toContain('data-learner-highlight');
  expect(localStorage.getItem(accountReadingStorageKey(501, '/second.pdf:/second.pdf', 'pdf-text-highlights'))).not.toContain('data-learner-highlight');
});

it('explains a scanned page and allows the learner to return to the original PDF', async () => {
  pdfText.mockResolvedValue({ items: [] });
  render(reading({ contentHtml: '', resourceUrl: '/scan.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  expect(await screen.findByText(/Extract text from this scanned page/)).toHaveAttribute('role', 'status');
  expect(extractScannedPage).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Original PDF' }));
  expect(screen.getByRole('region', { name: 'Original PDF page' }).querySelector('canvas')).toBeVisible();
});

it('extracts a scanned page on demand, applies tools, escapes markup and retains page text across views', async () => {
  const speak = vi.fn();
  vi.stubGlobal('speechSynthesis', { speak, cancel: vi.fn() });
  vi.stubGlobal('SpeechSynthesisUtterance', class { text: string; constructor(text: string) { this.text = text; } });
  pdfText.mockResolvedValue({ items: [] });
  vi.mocked(extractScannedPage).mockResolvedValue('Scanned <script>content</script>\n\nSecond paragraph.');
  render(reading({ contentHtml: '', resourceUrl: '/scan.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Extract page text' }));
  const surface = await screen.findByRole('region', { name: 'PDF text, page 1' });
  expect(surface).toHaveTextContent('Scanned <script>content</script>');
  expect(surface.querySelector('script')).toBeNull();
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Read aloud' })));
  await waitFor(() => expect(speak).toHaveBeenCalledOnce());
  expect(speak.mock.calls[0][0].text).toBe('Scanned <script>content</script> Second paragraph.');
  await act(async () => speak.mock.calls[0][0].onend());
  expect(screen.getByRole('button', { name: 'Read aloud' })).toHaveAttribute('aria-pressed', 'false');
  changePreferences();
  expectPreferences(surface);
  selectText(surface.querySelector('[data-reading-text]') as HTMLElement);
  fireEvent.click(screen.getByRole('button', { name: 'Original PDF' }));
  fireEvent.click(screen.getByRole('button', { name: 'Text reading view' }));
  expect((await screen.findByRole('region', { name: 'PDF text, page 1' })).querySelector('mark')).not.toBeNull();
  expect(extractScannedPage).toHaveBeenCalledTimes(1);
});

it('keeps OCR failures retryable and aborts a pending extraction when the reader changes page', async () => {
  pdfText.mockResolvedValue({ items: [] });
  vi.mocked(extractScannedPage).mockRejectedValueOnce(new Error('Please retry extraction.'));
  render(reading({ contentHtml: '', resourceUrl: '/scan.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Extract page text' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Please retry extraction.');
  let finish!: (text: string) => void;
  vi.mocked(extractScannedPage).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  fireEvent.click(screen.getByRole('button', { name: 'Extract page text' }));
  const signal = vi.mocked(extractScannedPage).mock.calls.at(-1)![2];
  fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
  expect(signal.aborted).toBe(true);
  await act(async () => finish('Previous page text.'));
  expect(screen.queryByText('Previous page text.')).not.toBeInTheDocument();
  expect(await screen.findByRole('button', { name: 'Extract page text' })).toBeEnabled();
});

it('shows extraction errors, allows retry and renders PDF markup as harmless text', async () => {
  pdfText.mockRejectedValueOnce(new Error('Synthetic extraction failure')).mockResolvedValue(textContent('<img src=x onerror=alert(1)>'));
  render(reading({ contentHtml: '', resourceUrl: '/retry.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not extract text');
  fireEvent.click(screen.getByRole('button', { name: 'Retry text view' }));
  const surface = await screen.findByRole('region', { name: 'PDF text, page 1' });
  expect(surface).toHaveTextContent('<img src=x onerror=alert(1)>');
  expect(surface.querySelector('img')).toBeNull();
});

it('discards an old page extraction response after navigating to another PDF page', async () => {
  let finish!: (value: ReturnType<typeof textContent>) => void;
  pdfText.mockImplementation(page => page === 1 ? new Promise(resolve => { finish = resolve; }) : Promise.resolve(textContent('Current page.')));
  render(reading({ contentHtml: '', resourceUrl: '/slow.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  await waitFor(() => expect(pdfText).toHaveBeenCalledWith(1));
  fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
  await screen.findByText('Current page.');
  await act(async () => finish(textContent('Stale page.')));
  expect(screen.queryByText('Stale page.')).not.toBeInTheDocument();
});

it('reports failed PDF annotation storage instead of displaying Saved', async () => {
  render(reading({ contentHtml: '', resourceUrl: '/full.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  selectText((await screen.findByRole('region', { name: 'PDF text, page 1' })).querySelector('[data-reading-text]') as HTMLElement);
  const original = Storage.prototype.setItem;
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (key, value) {
    if (key.endsWith('pdf-text-highlights')) throw new DOMException('Full', 'QuotaExceededError');
    original.call(this, key, value);
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save highlights' }));
  expect(screen.getByRole('alert')).toHaveTextContent('some highlights could not be saved');
  expect(screen.getByRole('button', { name: 'Save highlights' })).toBeVisible();
});

it('uses the same working tools for staff Preview as learner without writing progress', async () => {
  const module = { title: 'Synthetic module', weekStructure: [{ id: 'W1', weekNumber: 1, title: 'Week', components: [{
    id: 'STAFF-READ', type: 'reading', title: 'Staff reading', settings: { readingContent: '<p>Preview reading.</p>', resourceUrl: '/preview.pdf' },
  }] }] } as unknown as ModuleCatalogueItem;
  render(<LearnerPreview module={module} onClose={vi.fn()} />);
  await screen.findByText('Preview reading.');
  changePreferences();
  expectPreferences(screen.getByRole('region', { name: 'Reading text' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Text reading view' }));
  expectPreferences(await screen.findByRole('region', { name: 'PDF text, page 1' }));
  expect(within(screen.getByRole('dialog')).getByText('Preview only. Progress, attendance and assessment results are not saved.')).toBeVisible();
  expect(vi.mocked(fetch).mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(true);
});

vi.mock('@/hooks/useAuth.helpers', async importOriginal => ({
  ...await importOriginal<typeof import('@/hooks/useAuth.helpers')>(),
  AuthContext: (await import('react')).createContext({ auth: { account: { id: 501, role: 'learner', subjectType: 'learner', subjectId: 42 } } }),
}));
