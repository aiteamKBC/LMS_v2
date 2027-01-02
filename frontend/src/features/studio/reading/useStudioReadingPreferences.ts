import { useReadingPreferences } from '@/pages/learner/video-watch/useReadingPreferences';
import type { ReadingPreferences } from '@/pages/learner/video-watch/readingAccessibility';

export const DYSLEXIA_FRIENDLY_PREFERENCES: Partial<ReadingPreferences> = {
  font: 'dyslexia', colourMode: 'cream', lineHeight: 2, letterSpacing: 0.05, fontSize: 18,
};

export function useStudioReadingPreferences(componentId: string, persist: boolean) {
  const preferences = useReadingPreferences(componentId, persist);
  return { ...preferences, update: preferences.updateAndSave };
}
