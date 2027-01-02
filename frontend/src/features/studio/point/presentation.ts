import { normalizeAuthoredHtml, sanitizeCurriculumHtml } from '@/lib/curriculumHtml';
import { studioMetadata } from '../week/presentation';
import type { PointActivity } from './workspace';

/** Display labels only. Never used to classify or update a component. */
export function pointResourceTitle(activity: PointActivity, topic = ''): string {
  if (studioMetadata(activity).navigationOnly) return 'Section guide';
  let title = activity.title.replace(/^(?:(?:reading|video|podcast|audio|quiz|reflection)(?:\s*[·:]\s*|\s+[-–—]\s+))+/i, '').trim();
  title = title.replace(/^Narrated Section of the Book\s*[-–—]\s*/i, '');
  if (topic && title.toLocaleLowerCase().startsWith(topic.toLocaleLowerCase())) {
    const suffix = title.slice(topic.length);
    if (/^\s*[-–—]\s*\S/.test(suffix)) title = suffix.replace(/^\s*[-–—]\s*/, '').trim();
  }
  return title || activity.title;
}

/** Only exact authorised video URLs are removed from the overview copy. */
export function overviewGuideContent(content: string, videoUrls: readonly string[]): string {
  const document = new DOMParser().parseFromString(sanitizeCurriculumHtml(normalizeAuthoredHtml(content)), 'text/html');
  const urls = new Set(videoUrls);
  // Hide the importer-generated link introduction only when its entire list
  // is duplicated. Any unique resource or authored prose keeps the section.
  for (const list of document.querySelectorAll('ul,ol')) {
    const links = [...list.querySelectorAll('a[href]')];
    const paragraph = list.previousElementSibling;
    const heading = paragraph?.previousElementSibling;
    if (links.length && links.every(link => urls.has(link.getAttribute('href') ?? ''))
      && paragraph?.textContent?.trim() === 'Use these original links to open a video or download its companion material. If an embedded player does not load, open the video here.'
      && heading?.textContent?.trim() === 'Videos and downloads') {
      paragraph.remove(); heading.remove();
    }
  }
  for (const anchor of document.querySelectorAll('a[href]')) {
    if (!urls.has(anchor.getAttribute('href') ?? '')) continue;
    const parent = anchor.parentElement;
    if (parent && ['LI', 'P'].includes(parent.tagName) && parent.textContent?.trim() === anchor.textContent?.trim() && parent.children.length === 1) parent.remove();
    else anchor.replaceWith(document.createTextNode(anchor.textContent ?? ''));
  }
  for (const list of document.querySelectorAll('ul,ol')) if (!list.textContent?.trim() && !list.children.length) list.remove();
  return document.body.innerHTML;
}

