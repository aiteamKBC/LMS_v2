import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';
import { isStudioNavigationOnly } from '../week/presentation';

export function canPreviewCompletedWeek(hostname: string): boolean {
  return import.meta.env.DEV && ['localhost', '127.0.0.1', '[::1]'].includes(hostname);
}

export function localCompletionPreview(search: string, hostname: string): boolean {
  return canPreviewCompletedWeek(hostname)
    && new URLSearchParams(search).get('previewCompletedWeek') === '1';
}

/** A detached presentation snapshot. Never prime caches or pass it to an activity engine. */
export function completedWeekPresentation(selected: CanonicalSelectedWeek): CanonicalSelectedWeek {
  return { ...selected, activities: selected.activities.map(activity => isStudioNavigationOnly(activity)
    ? activity : { ...activity, status: 'completed' }) };
}
