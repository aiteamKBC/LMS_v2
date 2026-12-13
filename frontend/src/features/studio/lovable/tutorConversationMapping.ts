import { isReadingRoomAudio, type Activity } from './model';
import { isStudioNavigationOnly } from '../week/presentation';

/** Physical IDs from the authorized projection. No client-side title or parent guesses. */
export function tutorConversationMapping(activities: Activity[], readingId: string, readingScope = activities) {
  const readings = readingScope.filter(a => a.type === 'reading' && !isStudioNavigationOnly(a.canonical));
  const recordings = activities.filter(isReadingRoomAudio);
  return {
    readings,
    linked: readings.some(r => r.id === readingId) ? recordings.filter(a => a.canonical.sourceReadingComponentIds?.includes(readingId)) : [],
    unresolved: recordings.filter(a => !readings.some(r => a.canonical.sourceReadingComponentIds?.includes(r.id))),
  };
}

/** Keep Point navigation and add only explicitly related assigned resources. */
export function tutorConversationActivities(assigned: Activity[], activeId: string, pointActivities: Activity[] = []) {
  const active = assigned.find(a => a.id === activeId);
  if (!active) return pointActivities;
  const readingIds = new Set(active.type === 'reading' ? [active.id]
    : isReadingRoomAudio(active) ? active.canonical.sourceReadingComponentIds ?? [] : []);
  const pointIds = new Set(pointActivities.map(a => a.id));
  return assigned.filter(a => pointIds.has(a.id) || a.id === activeId || (a.type === 'reading' && readingIds.has(a.id))
    || (isReadingRoomAudio(a) && a.canonical.sourceReadingComponentIds?.some(id => readingIds.has(id))));
}

