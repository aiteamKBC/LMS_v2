import { describe, expect, it } from 'vitest';
import { embeddedCurriculumPdfUrl, embeddedReadingPdfs } from './embeddedReadingPdf';

const path = '/curriculum_api/curriculum/uploads/MOD/COMP/book.pdf';
const origin = 'https://lms.kentbusinesscollege.org';

describe('embedded curriculum PDF references', () => {
  it('recognises the native route and historical LMS origin, discarding viewer fragments', () => {
    expect(embeddedCurriculumPdfUrl(`${origin}${path}#view=Fit&navpanes=0`)).toBe(path);
    expect(embeddedCurriculumPdfUrl(path)).toBe(path);
  });
  it.each([`https://other.invalid${path}`, `//lms.kentbusinesscollege.org${path}`,
    `${path}?version=1`, path.replace('/MOD/', '/../'), path.replace('/MOD/', '/%2e%2e/'),
    path.replace('/MOD/', '/%252e%252e/'), path.replace('/MOD/', '/%5c/'),
    path.replace('/MOD/', '/%00/'), path.replace('book.pdf', 'slides.pptx')])('rejects ambiguous or unrelated reference %s', url => {
    expect(embeddedCurriculumPdfUrl(url)).toBeNull();
  });
  it('preserves authored guidance and marks while removing protected iframe/object/embed requests', () => {
    const { html, documents } = embeddedReadingPdfs(`<p><mark>Keep this note</mark></p><iframe src="${origin}${path}#view=Fit" title="Handbook"></iframe><object data="${path}"></object><embed src="${path}" /><iframe src="https://www.youtube.com/embed/video"></iframe>`);
    expect(documents).toEqual([{ url: path, title: 'Handbook' }]);
    expect(html).toContain('<mark>Keep this note</mark>');
    expect(html).toContain('youtube.com/embed/video');
    expect(html).not.toContain(origin);
    expect(html).not.toContain(path);
  });
});
