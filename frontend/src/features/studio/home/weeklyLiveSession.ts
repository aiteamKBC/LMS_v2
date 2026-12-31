import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';

type Activity = CanonicalSelectedWeek['activities'][number];

/** Only the server's resolved occurrence can merge a card with the weekly session. */
export function weeklySessionIdentity(activity: Activity) {
  const studio = 'studio' in activity ? activity.studio : null;
  if (!studio || typeof studio !== 'object' || !('liveSession' in studio)) return null;
  const value = studio.liveSession;
  if (!value || typeof value !== 'object'
    || !('occurrenceId' in value) || typeof value.occurrenceId !== 'string' || !value.occurrenceId
    || !('seriesId' in value) || typeof value.seriesId !== 'string' || !value.seriesId
    || !('sessionNumber' in value) || typeof value.sessionNumber !== 'number'
    || !Number.isSafeInteger(value.sessionNumber) || value.sessionNumber < 1) return null;
  return { occurrenceId: value.occurrenceId, seriesId: value.seriesId, sessionNumber: value.sessionNumber,
    recordingReady: 'recordingReady' in value && value.recordingReady === true };
}

export function matchesWeeklySession(activity: Activity, session: CanonicalSelectedWeek['liveSession'], moduleId: string) {
  if (!session || activity.type.replace(/-/g, '_').trim().toLowerCase() !== 'live_session') return false;
  const identity = weeklySessionIdentity(activity);
  return !!identity && (session.id === identity.occurrenceId || session.id === `${identity.occurrenceId}:${moduleId}`);
}
