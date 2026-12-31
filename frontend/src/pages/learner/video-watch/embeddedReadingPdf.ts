const UPLOAD_PREFIX = '/curriculum_api/curriculum/uploads/';
const AUTHORED_ORIGIN = 'https://lms.kentbusinesscollege.org';

/** A curriculum storage reference, never an arbitrary URL proxy. The existing
 * authenticated PDF fetch/parser must verify the destination before rendering.
 * Fragments describe a browser viewer, not a different stored document. */
export function embeddedCurriculumPdfUrl(value: string): string | null {
  const text = value.trim();
  if (!text.startsWith(UPLOAD_PREFIX) && !text.startsWith(`${AUTHORED_ORIGIN}${UPLOAD_PREFIX}`)) return null;
  try {
    // Inspect the raw path before URL normalisation can erase traversal.
    const path = text.replace(AUTHORED_ORIGIN, '').split('#')[0];
    const decoded = decodeURIComponent(path);
    if (decoded.includes('?') || /[\\%]/.test(decoded) || [...decoded].some(char => char.charCodeAt(0) < 32)
      || decoded.slice(UPLOAD_PREFIX.length).split('/').some(part => !part || part === '.' || part === '..')
      || !decoded.toLowerCase().endsWith('.pdf')) return null;
    return path;
  } catch { return null; }
}

/** Remove supported embeds from the HTML surface so they cannot contact the
 * authored Production origin. Keep surrounding guidance and existing marks. */
export function embeddedReadingPdfs(html: string, placeholders = false) {
  const root = document.createElement('div');
  root.innerHTML = html;
  const documents: { url: string; title: string }[] = [];
  root.querySelectorAll('iframe,embed,object').forEach(element => {
    const url = embeddedCurriculumPdfUrl(element.getAttribute(element.tagName === 'OBJECT' ? 'data' : 'src') || '');
    if (!url) return;
    if (!documents.some(item => item.url === url)) documents.push({ url, title: element.getAttribute('title') || 'Reading document' });
    if (placeholders) {
      const slot = document.createElement('div');
      slot.dataset.embeddedPdf = url;
      element.replaceWith(slot);
    } else element.remove();
  });
  return { html: documents.length ? root.innerHTML : html, documents };
}
