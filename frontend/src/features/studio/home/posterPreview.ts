import { createCachedResource, DEFAULT_TTL_MS } from '@/api/cachedRequest';
import { subscribeLearnerReadInvalidation } from '@/api/learnerRead';

async function renderFirstPage(key: string): Promise<string> {
  const [, url] = JSON.parse(key) as [string, string, string | null];
  const engine = import('pdfjs-dist');
  const controller = new AbortController();
  const read = async (begin: number, end: number) => {
    const response = await fetch(url, { credentials: 'same-origin', signal: controller.signal, headers: { Range: `bytes=${begin}-${end - 1}` } });
    if (!response.ok) throw new Error('Poster document unavailable');
    const bytes = new Uint8Array(await response.arrayBuffer());
    if (response.status === 200 && begin === 0) return { bytes, total: bytes.length, ranged: false };
    const range = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(response.headers.get('content-range') || '');
    if (response.status !== 206 || !range || Number(range[1]) !== begin
      || Number(range[2]) + 1 !== Math.min(end, Number(range[3]))
      || bytes.length !== Number(range[2]) - begin + 1) throw new Error('Invalid poster byte range');
    return { bytes, total: Number(range[3]), ranged: true };
  };
  // Explicit ranges also work when shared file delivery gzip-encodes each
  // response and PDF.js cannot auto-detect the uncompressed Content-Length.
  // The authored image-only covers are about 4.6 MB. A bounded first read
  // avoids serial header/tail/image requests without fetching huge PDFs whole.
  const [{ GlobalWorkerOptions, getDocument, PDFDataRangeTransport }, first] = await Promise.all([
    engine, read(0, 5 * 1024 * 1024),
  ]).catch(error => { controller.abort(); throw error; });
  GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).toString();
  let rejectRange: (reason: unknown) => void;
  const rangeFailure = new Promise<never>((_resolve, reject) => { rejectRange = reject; });
  class PosterRange extends PDFDataRangeTransport {
    requestDataRange(begin: number, end: number) {
      void read(begin, end).then(result => {
        if (!result.ranged || result.total !== first.total) throw new Error('Poster document changed during loading');
        this.onDataRange(begin, result.bytes);
      }).catch(error => { if (!controller.signal.aborted) rejectRange(error); });
    }
    abort() { controller.abort(); }
  }
  const loading = getDocument({ ...(first.bytes.length < first.total ? { range: new PosterRange(first.total, first.bytes), length: first.total } : { data: first.bytes }),
    disableAutoFetch: true, disableStream: true, rangeChunkSize: 65536 });
  try {
    return await Promise.race([rangeFailure, (async () => {
      const pdf = await loading.promise;
      const page = await pdf.getPage(1);
      const size = page.getViewport({ scale: 1 });
      // The same image is used in the enlarged poster dialog. Keep enough
      // detail for that view, while bounding canvas memory for large PDFs.
      const viewport = page.getViewport({ scale: Math.min(2048 / size.width, 2048 / size.height) });
      const canvas = document.createElement('canvas');
      canvas.width = Math.ceil(viewport.width); canvas.height = Math.ceil(viewport.height);
      const context = canvas.getContext('2d');
      if (!context) throw new Error('Poster preview is unavailable');
      await page.render({ canvas, canvasContext: context, viewport }).promise;
      const image = canvas.toDataURL('image/png');
      page.cleanup();
      return image;
    })()]);
  } finally { controller.abort(); await loading.destroy(); }
}

const versioned = createCachedResource('studio-poster-thumbnails', renderFirstPage, 5 * 60 * 1000, 12);
// Short revisit reuse for mutable URLs; saves/account changes still invalidate
// immediately, and expiry re-reads the document instead of assuming immutability.
const unversioned = createCachedResource('studio-poster-thumbnails-unversioned', renderFirstPage, DEFAULT_TTL_MS, 4);
subscribeLearnerReadInvalidation(() => { versioned.invalidate(); unversioned.invalidate(); });

export function posterPreview(scope: string, url: string, version: string | null) {
  return (version ? versioned : unversioned).read(JSON.stringify([scope, url, version]));
}

export function peekPosterPreview(scope: string, url: string, version: string | null) {
  return (version ? versioned : unversioned).peek(JSON.stringify([scope, url, version]));
}
