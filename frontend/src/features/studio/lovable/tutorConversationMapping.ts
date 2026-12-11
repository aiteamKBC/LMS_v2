import { isReadingRoomAudio, type Activity } from './model';
import { isStudioNavigationOnly } from '../week/presentation';

/** Physical IDs within the authorized Point only. No title, ordering or parent fallback. */
export function tutorConversationMapping(activities: Activity[], readingId: string) {
  const readings = activities.filter(a => a.type === 'reading' && !isStudioNavigationOnly(a.canonical));
  const recordings = activities.filter(isReadingRoomAudio);
  return {
    readings,
    linked: readings.some(r => r.id === readingId) ? recordings.filter(a => a.canonical.sourceReadingComponentIds?.includes(readingId)) : [],
    unresolved: recordings.filter(a => !readings.some(r => a.canonical.sourceReadingComponentIds?.includes(r.id))),
  };
}

