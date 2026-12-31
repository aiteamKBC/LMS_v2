import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AccessibleReadingMaterial, InlineAttachmentPreview } from './page';
import type { JourneyComponent } from '@/utils/learnerJourney';
import { AuthContext, type RbacContextValue } from '@/hooks/useAuth.helpers';
import { accountReadingStorageKey } from './useReadingPreferences';

const mocks = vi.hoisted(() => ({ getPage: vi.fn(), fetchPdf: vi.fn() }));
vi.mock('@/api/pdfResource', () => ({ fetchPdfResource: mocks.fetchPdf, fetchAttachmentResource: vi.fn() }));
vi.mock('pdfjs-dist', () => ({
  GlobalWorkerOptions: {},
  getDocument: () => ({ promise: Promise.resolve({ numPages: 2, getPage: mocks.getPage, cleanup: vi.fn() }) }),
}));

const component: JourneyComponent = {
  componentId: 'PDF-NAV', title: 'Reading', type: 'reading', expectedOtjh: 0,
  resourceUrl: '/synthetic-reading.pdf', fileName: 'synthetic-reading.pdf',
};
let documentTop = 180;

beforeEach(() => {
  localStorage.clear();
  documentTop = 180;
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Unexpected network request'))));
  vi.stubGlobal('innerHeight', 800);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(() => (
    { top: documentTop, bottom: documentTop + 576, left: 0, right: 900, width: 900, height: 576, x: 0, y: documentTop, toJSON: () => ({}) }
  ));
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ clearRect: vi.fn() } as unknown as CanvasRenderingContext2D);
  mocks.fetchPdf.mockResolvedValue({ ok: true, arrayBuffer: async () => new ArrayBuffer(8) });
  mocks.getPage.mockResolvedValue({
    getViewport: () => ({ width: 900, height: 1200 }),
    render: () => ({ promise: Promise.resolve(), cancel: vi.fn() }),
    getTextContent: async () => ({ items: [{ str: 'Synthetic reading text.', hasEOL: true, transform: [1, 0, 0, 1, 0, 0], width: 150, height: 12 }] }),
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

describe('Learner PDF side navigation', () => {
  it.each([false, true])('moves PDF controls out of the toolbar and preserves page limits (compact=%s)', async compactDocument => {
    render(<AccessibleReadingMaterial component={component} title="Reading" showToolbar={false} compactDocument={compactDocument} />);
    const nav = await screen.findByRole('navigation', { name: 'PDF pages' });
    expect(screen.queryByRole('button', { name: /Read page aloud|Stop reading page/, hidden: true })).toBeNull();
    expect(screen.getAllByRole('button', { name: 'Next page' })).toHaveLength(1);
    expect(within(nav).getByRole('button', { name: 'Previous page' })).toBeDisabled();
    await waitFor(() => expect(nav.style.top).toBe('220px'));

    fireEvent.click(within(nav).getByRole('button', { name: 'Next page' }));
    await waitFor(() => expect(mocks.getPage).toHaveBeenCalledWith(2));
    expect(screen.getByText('Page 2 of 2')).toBeVisible();
    expect(within(nav).getByRole('button', { name: 'Next page' })).toBeDisabled();
    fireEvent.click(within(nav).getByRole('button', { name: 'Previous page' }));
    expect(screen.getByText('Page 1 of 2')).toBeVisible();

    documentTop = 80;
    fireEvent.scroll(window);
    await waitFor(() => expect(nav.style.top).toBe('320px'));
    expect(fetch).not.toHaveBeenCalled();
  });

  it('keeps text reading navigation usable when switching views', async () => {
    render(<AccessibleReadingMaterial component={component} title="Reading" showToolbar={false} />);
    await screen.findByRole('navigation', { name: 'PDF pages' });
    fireEvent.click(screen.getByRole('button', { name: 'Text reading view' }));
    expect(screen.queryByRole('button', { name: /Read page aloud|Stop reading page/, hidden: true })).toBeNull();
    expect(screen.queryByRole('navigation', { name: 'PDF pages' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await screen.findByText('Synthetic reading text.');
    expect(screen.getByText('Page 2 of 2')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Original PDF' }));
    const nav = screen.getByRole('navigation', { name: 'PDF pages' });
    expect(within(nav).getByRole('button', { name: 'Next page' })).toBeDisabled();
    await act(async () => {});
  });

  it('preserves toolbar navigation in attachment previews outside reading', async () => {
    render(<InlineAttachmentPreview url="/synthetic-attachment.pdf" title="Attachment" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Next page' }));
    expect(screen.getByRole('button', { name: 'Read page aloud' })).toBeVisible();
    expect(screen.getByText('Page 2 of 2')).toBeVisible();
    expect(screen.queryByRole('navigation', { name: 'PDF pages' })).not.toBeInTheDocument();
    await act(async () => {});
  });

  it.each([false, true])('clears only the current page from the button beside Marker and preserves explicit saving (compact=%s)', async compactDocument => {
    const key = accountReadingStorageKey(42, component.componentId, 'pdf-highlights');
    const mark = { x: 0.1, y: 0.1, width: 0.2, height: 0.05 };
    const storedMarks = { 1: [mark], 2: [{ ...mark, y: 0.3 }] };
    localStorage.setItem(key, JSON.stringify(storedMarks));
    const auth = { auth: { account: { id: 42, role: 'learner', subjectType: 'learner', subjectId: 42 } } } as RbacContextValue;
    const view = render(<AuthContext.Provider value={auth}>
      <AccessibleReadingMaterial component={component} title="Reading" showToolbar={false} compactDocument={compactDocument} />
    </AuthContext.Provider>);
    await screen.findByRole('navigation', { name: 'PDF pages' });
    if (compactDocument) fireEvent.click(screen.getByText('Document tools'));
    const clear = screen.getByRole('button', { name: 'Clear marks on this page' });
    const save = screen.getByRole('button', { name: 'Save marks' });
    expect(clear.nextElementSibling).toBe(save);
    expect(save).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Marker' }).nextElementSibling).toBe(clear);
    expect(within(screen.getByRole('region', { name: 'Original PDF page' })).queryByRole('button', { name: 'Clear marks on this page' })).toBeNull();
    expect(view.container.querySelectorAll('svg[aria-label="PDF highlight layer"] rect')).toHaveLength(1);
    fireEvent.click(clear);
    expect(view.container.querySelectorAll('svg[aria-label="PDF highlight layer"] rect')).toHaveLength(0);
    expect(clear).toBeDisabled();
    expect(save).toBeEnabled();
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual(storedMarks);
    fireEvent.click(save);
    expect(save).toBeDisabled();
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ 1: [], 2: storedMarks[2] });
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    expect(view.container.querySelectorAll('svg[aria-label="PDF highlight layer"] rect')).toHaveLength(1);
    expect(clear).toBeEnabled();
    fireEvent.click(clear);
    expect(save).toBeEnabled();
    const write = vi.spyOn(Storage.prototype, 'setItem').mockImplementationOnce(() => { throw new Error('Storage full'); });
    fireEvent.click(save);
    expect(screen.getByRole('alert')).toHaveTextContent('Could not save PDF marks on this device.');
    expect(save).toBeEnabled();
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ 1: [], 2: storedMarks[2] });
    fireEvent.click(save);
    expect(save).toBeDisabled();
    expect(write).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ 1: [], 2: [] });
    expect(fetch).not.toHaveBeenCalled();
    await act(async () => {});
  });
});
