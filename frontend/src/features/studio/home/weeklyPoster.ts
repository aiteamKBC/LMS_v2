import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';

export type WeeklyPoster = { componentId: string; title: string; url: string; version: string | null };

export function assignedWeeklyPoster(selected: CanonicalSelectedWeek): WeeklyPoster | null {
  // Only the scoped Studio server projection can identify a poster. Do not
  // infer roles from titles/types or search other curriculum copies.
  for (const activity of selected.activities) {
    if (activity.contentAvailable === false || (activity.pointNumber ?? 0) > 0) continue;
    const studio = 'studio' in activity ? activity.studio : null;
    if (!studio || typeof studio !== 'object' || !('poster' in studio)) continue;
    const value = studio.poster;
    if (!value || typeof value !== 'object' || !('url' in value) || typeof value.url !== 'string') continue;
    if (!/^https:\/\//i.test(value.url) && !value.url.startsWith('/curriculum_api/curriculum/uploads/')) continue;
    return { componentId: activity.id, title: activity.title, url: value.url,
      version: 'version' in value && typeof value.version === 'string' ? value.version : null };
  }
  return null;
}
