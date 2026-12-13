import { isReadingRoomAudio, type Activity } from './model';
import { isStudioNavigationOnly } from '../week/presentation';

/** Physical IDs from the authorized projection. No client-side title or parent guesses. */
export function tutorConversationMapping(activities: Activity[], readingId: string, readingScope = activities) {
  const readings = readingScope.filter(a => a.type === 'reading' && !isStudioNavigationOnly(a.canonical));
  const recordings = activities.filter(isReadingRoomAudio);
  const destinations = (audio: Activity) => readings.filter(r => !audio.canonical.sourceReadingComponentIds?.length && r.canonical.contentAvailable === true
    && audio.canonical.additionalPointReadingRoomIds?.includes(r.id));
  return {
    readings,
    linked: readings.some(r => r.id === readingId) ? recordings.filter(a => a.canonical.sourceReadingComponentIds?.includes(readingId)) : [],
    additional: recordings.filter(a => !a.canonical.sourceReadingComponentIds?.length
      && a.canonical.contentAvailable === true && destinations(a).some(r => r.id === readingId)),
    unresolved: recordings.filter(a => !readings.some(r => a.canonical.sourceReadingComponentIds?.includes(r.id))
      && !(a.canonical.contentAvailable === true && destinations(a).length)),
  };
}

/** Keep Point navigation and add only explicitly related assigned resources. */
export function tutorConversationActivities(assigned: Activity[], activeId: string, pointActivities: Activity[] = []) {
  const active = assigned.find(a => a.id === activeId);
  if (!active) return pointActivities;
  const readingIds = new Set(active.type === 'reading' ? [active.id]
    : isReadingRoomAudio(active) ? [...active.canonical.sourceReadingComponentIds ?? [], ...active.canonical.additionalPointReadingRoomIds ?? []] : []);
  const pointIds = new Set(pointActivities.map(a => a.id));
  return assigned.filter(a => pointIds.has(a.id) || a.id === activeId || (a.type === 'reading' && readingIds.has(a.id))
    || (isReadingRoomAudio(a) && [...a.canonical.sourceReadingComponentIds ?? [], ...a.canonical.additionalPointReadingRoomIds ?? []].some(id => readingIds.has(id))));
}

