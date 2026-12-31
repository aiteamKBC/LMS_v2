import type { LearnerComponentEntry } from '@/api/learnerDetail';
import { looksLikeHtml, normalizeAuthoredHtml, sanitizeCurriculumHtml } from '@/lib/curriculumHtml';

/** Exact resource identity: query strings and file fragments remain significant. */
export function guidanceResourceKey(value: string): string {
  try { return new URL(value, window.location.origin).href; } catch { return value; }
}

export function componentResourceUrls(component: LearnerComponentEntry): string[] {
  return [component.resourceUrl, component.videoUrl, component.alternativeYouTubeUrl, component.audioUrl,
    ...(component.files ?? []).map(file => file.url)].filter((url): url is string => !!url);
}

/** Display-only content; never mounts a learner activity, player or timing hook. */
export function navigationGuidanceHtml(component: LearnerComponentEntry, seen: Set<string>, guideIds: Set<string>): string {
  const doc = document.implementation.createHTMLDocument('');
  const value = normalizeAuthoredHtml(component.contentHtml || component.description || '');
  if (looksLikeHtml(value)) doc.body.innerHTML = sanitizeCurriculumHtml(value);
  else { const paragraph = doc.createElement('p'); paragraph.textContent = value; doc.body.append(paragraph); }
  // Preserve unique media as explicit links, without automatic embedded playback.
  for (const media of doc.body.querySelectorAll('iframe,video,audio')) {
    const urls = [media.getAttribute('src'), ...Array.from(media.querySelectorAll('source')).map(source => source.getAttribute('src'))];
    for (const url of urls.filter((url): url is string => !!url)) {
      const link = doc.createElement('a'); link.href = url; link.textContent = media.getAttribute('title') || 'Open resource';
      media.before(link);
    }
    media.remove();
  }
  for (const url of componentResourceUrls(component)) {
    if ([...doc.body.querySelectorAll('a[href]')].some(link => guidanceResourceKey(link.getAttribute('href')!) === guidanceResourceKey(url))) continue;
    const p = doc.createElement('p'), link = doc.createElement('a');
    link.href = url; link.textContent = component.files?.find(file => file.url === url)?.fileName || component.fileName || 'Open resource';
    p.append(link); doc.body.append(p);
  }
  for (const link of doc.body.querySelectorAll('a[href]')) {
    const href = link.getAttribute('href')!;
    let navigationLink = false;
    try {
      const url = new URL(href, window.location.origin);
      const ids = [...url.pathname.split('/').map(part => decodeURIComponent(part)), ...url.searchParams.values()];
      navigationLink = url.origin === window.location.origin && ids.some(id => guideIds.has(id));
    } catch { /* The shared sanitizer handles malformed links. */ }
    const key = guidanceResourceKey(href);
    if (navigationLink || seen.has(key)) {
      const item = link.closest('li');
      if (item && item.textContent?.trim() === link.textContent?.trim()) item.remove();
      else link.replaceWith(doc.createTextNode(link.textContent || ''));
    } else seen.add(key);
  }
  for (const list of doc.body.querySelectorAll('ul,ol')) if (!list.children.length) list.remove();
  return sanitizeCurriculumHtml(doc.body.innerHTML);
}
