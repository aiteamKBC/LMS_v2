import { createContext } from 'react';

/** Studio opts in; existing Tab View readers retain their line ruler and markup. */
export const ReadingParagraphContext = createContext(false);

const authoredBlock = 'p,h1,h2,h3,h4,h5,h6,li,blockquote,pre,td,th,figure';
const structuralBlock = `${authoredBlock},div,section,article,ul,ol,table,thead,tbody,tfoot,tr,hr`;

function paragraphEnds(text: string): number[] {
  const lines = [...text.matchAll(/\n[ \t]*\n+/gu)].map(match => match.index! + match[0].length);
  if (lines.length) return [...lines, text.length].filter((end, index, all) => end > 0 && all.indexOf(end) === index);
  const ends: number[] = [];
  let start = 0;
  let sentences = 0;
  for (const match of text.matchAll(/[.!?؟]["'”’\])]*\s+(?=\S)/gu)) {
    const end = match.index! + match[0].length;
    sentences += 1;
    if (sentences >= 3 || end - start >= 400) { ends.push(end); start = end; sentences = 0; }
  }
  // Unpunctuated text still gets readable blocks, at word boundaries only.
  if (!ends.length && text.length > 700) {
    for (const match of text.matchAll(/\s+/gu)) {
      const end = match.index! + match[0].length;
      if (end - start >= 500 && end < text.length) { ends.push(end); start = end; }
    }
  }
  if (ends.at(-1) !== text.length) ends.push(text.length);
  return ends;
}

/** Add display paragraphs only to unstructured inline runs. Never rewrite authored blocks. */
export function paragraphReadingHtml(html: string): string {
  const root = document.createElement('div');
  root.innerHTML = html;
  const split = (paragraph: HTMLElement) => {
    // Do not split links, IDs on nested content, media or existing highlight marks.
    if (paragraph.children.length) return;
    const text = paragraph.textContent || '';
    const ends = paragraphEnds(text);
    if (ends.length < 2) return;
    let start = 0;
    for (const end of ends) {
      const block = paragraph.cloneNode(false) as HTMLElement;
      if (start) block.removeAttribute('id');
      block.dataset.readingParagraph = '';
      block.textContent = text.slice(start, end);
      paragraph.before(block);
      start = end;
    }
    paragraph.remove();
  };
  const originalParagraphs = root.querySelectorAll<HTMLElement>('p');
  if (originalParagraphs.length === 1 && (originalParagraphs[0].textContent?.length ?? 0) > 700) split(originalParagraphs[0]);
  const normalize = (container: HTMLElement) => {
    let run: Node[] = [];
    const flush = () => {
      if (!run.length) return;
      if (!run.map(node => node.textContent || '').join('').trim()) { run = []; return; }
      const paragraph = document.createElement('p');
      paragraph.dataset.readingParagraph = '';
      container.insertBefore(paragraph, run[0]);
      run.forEach(node => paragraph.append(node));
      run = [];
      split(paragraph);
    };
    for (const child of [...container.childNodes]) {
      if (child instanceof HTMLElement && child.matches(structuralBlock)) {
        flush();
        if (!child.matches(authoredBlock)) normalize(child);
      } else {
        const paragraphBreak = child.nodeName === 'BR' && run.at(-1)?.nodeName === 'BR';
        run.push(child);
        if (paragraphBreak) flush();
      }
    }
    flush();
  };
  normalize(root);
  return root.innerHTML;
}

export function readingParagraphElements(root: HTMLElement): HTMLElement[] {
  const candidates = [...root.querySelectorAll<HTMLElement>(`[data-reading-text] :is(${authoredBlock})`)];
  return candidates.filter(element => element.textContent?.trim() && !element.closest('[hidden]')
    && !candidates.some(other => other !== element && element.contains(other)));
}
