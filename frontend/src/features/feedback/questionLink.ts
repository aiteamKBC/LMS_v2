import type { FeedbackQuestion } from '@/api/feedback';

export function questionLink(config: FeedbackQuestion['config']): { label: string; url: string } | null {
  if (typeof config.linkLabel !== 'string' || typeof config.linkUrl !== 'string') return null;
  const label = config.linkLabel.trim();
  const url = config.linkUrl.trim();
  if (!label || label.length > 255 || !url || url.length > 2048 || /\s/.test(url)) return null;
  try {
    const parsed = new URL(url);
    return /^https?:\/\//i.test(url) && ['http:', 'https:'].includes(parsed.protocol) && parsed.hostname
      ? { label, url } : null;
  } catch {
    return null;
  }
}
