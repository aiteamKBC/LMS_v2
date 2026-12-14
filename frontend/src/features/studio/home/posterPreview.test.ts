import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { posterPreview } from './posterPreview';
const mocks = vi.hoisted(() => ({ getDocument: vi.fn(), destroy: vi.fn(), page: vi.fn(), render: vi.fn() }));
vi.mock('pdfjs-dist', () => ({ GlobalWorkerOptions: {}, getDocument: mocks.getDocument, PDFDataRangeTransport: class { onDataRange() {} } }));
beforeEach(() => {
  clearAllCachedResources(); vi.clearAllMocks();
  mocks.render.mockReturnValue({ promise: Promise.resolve() });
  mocks.page.mockResolvedValue({ getViewport: ({ scale }: { scale: number }) => ({ width: 600 * scale, height: 800 * scale }), render: mocks.render, cleanup: vi.fn() });
  mocks.getDocument.mockReturnValue({ promise: Promise.resolve({ getPage: mocks.page }), destroy: mocks.destroy });
  vi.stubGlobal('fetch', vi.fn(async () => new Response(new Uint8Array([1, 2, 3]), { status: 206, headers: { 'Content-Range': 'bytes 0-2/3' } })));
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({} as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue('data:image/png;base64,cG9zdGVy');
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); clearAllCachedResources(); });
it('renders only page one using byte ranges and bounds the preview while retaining aspect ratio', async () => {
  await posterPreview('A:L:M:W:C', '/poster.pdf', 'v1');
  expect(fetch).toHaveBeenCalledWith('/poster.pdf', expect.objectContaining({ headers: { Range: 'bytes=0-65535' } }));
  expect(mocks.getDocument).toHaveBeenCalledWith(expect.objectContaining({ range: expect.any(Object), length: 3, disableAutoFetch: true, disableStream: true, rangeChunkSize: 65536 }));
  expect(mocks.page).toHaveBeenCalledExactlyOnceWith(1);
  expect(mocks.render.mock.calls[0][0].viewport).toEqual({ width: 1536, height: 2048 });
  expect(HTMLCanvasElement.prototype.toDataURL).toHaveBeenCalledExactlyOnceWith('image/png');
  expect(mocks.destroy).toHaveBeenCalledOnce();
});
it.each([[1024, 1536], [12000, 8000], [100, 150]])('retains poster detail and bounds canvas memory for a %s by %s PDF', async (width, height) => {
  mocks.page.mockResolvedValue({ getViewport: ({ scale }: { scale: number }) => ({ width: width * scale, height: height * scale }), render: mocks.render, cleanup: vi.fn() });
  await posterPreview('A', '/poster.pdf', 'v1');
  const { canvas, viewport } = mocks.render.mock.calls[0][0];
  expect(Math.max(canvas.width, canvas.height)).toBe(2048);
  expect(canvas.width * canvas.height).toBeLessThanOrEqual(2048 * 2048);
  expect(viewport.width / viewport.height).toBeCloseTo(width / height);
  if (width === 1024) {
    expect(canvas.width).toBeGreaterThanOrEqual(width);
    expect(canvas.height).toBeGreaterThanOrEqual(height);
  }
});
it('fails closed on mismatched ranges and supports servers that return the full first response', async () => {
  vi.mocked(fetch).mockResolvedValueOnce(new Response(new Uint8Array([1, 2, 3]), { status: 206, headers: { 'Content-Range': 'bytes 7-9/10' } }));
  await expect(posterPreview('A', '/bad.pdf', 'v1')).rejects.toThrow('Invalid poster byte range');
  expect(mocks.getDocument).not.toHaveBeenCalled();
  vi.mocked(fetch).mockResolvedValueOnce(new Response(new Uint8Array([1, 2, 3])));
  await posterPreview('A', '/full.pdf', 'v1');
  expect(mocks.getDocument).toHaveBeenCalledWith(expect.objectContaining({ data: new Uint8Array([1, 2, 3]) }));
});
it('deduplicates and caches only the same account/document/version', async () => {
  await Promise.all([posterPreview('A:L:M:W:C', '/poster.pdf', 'v1'), posterPreview('A:L:M:W:C', '/poster.pdf', 'v1')]);
  await posterPreview('A:L:M:W:C', '/poster.pdf', 'v1');
  expect(mocks.getDocument).toHaveBeenCalledOnce();
  await posterPreview('A:L:M:W:C', '/poster.pdf', 'v2');
  await posterPreview('OTHER:L:M:W:C', '/poster.pdf', 'v2');
  expect(mocks.getDocument).toHaveBeenCalledTimes(3);
});
it('does not reuse unversioned thumbnails or failures, and releases the PDF worker on failure', async () => {
  await posterPreview('A', '/poster.pdf', null); await posterPreview('A', '/poster.pdf', null);
  expect(mocks.getDocument).toHaveBeenCalledTimes(2);
  mocks.page.mockRejectedValueOnce(new Error('Unavailable'));
  await expect(posterPreview('A', '/broken.pdf', 'v1')).rejects.toThrow('Unavailable');
  expect(mocks.destroy).toHaveBeenCalledTimes(3);
  await posterPreview('A', '/broken.pdf', 'v1'); expect(mocks.getDocument).toHaveBeenCalledTimes(4);
});
