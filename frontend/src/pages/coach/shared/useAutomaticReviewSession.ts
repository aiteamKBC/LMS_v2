import { useEffect, useState } from 'react';
import { fetchAutomaticReviewSession, type AutomaticReviewSession, type ReviewInstanceFormDefinition } from '@/api/reviewInstances';

export function useAutomaticReviewSession(definition: ReviewInstanceFormDefinition | null, workspace = '') {
  const booking = definition?.booking;
  const supported = ['mcm', 'progress_review', 'aptem_mcm', 'aptem_progress_review'].includes(definition?.template?.reviewTypeCode || '');
  const linked = Boolean(definition?.calendarMeeting || (booking?.eventKey && booking.syncState === 'synced')
    || (definition?.migratedForm && definition.instance.status === 'completed'));
  const id = supported && linked && !booking?.conflict ? definition?.instance.id : undefined;
  const key = JSON.stringify([id, workspace, booking?.eventKey, booking?.scheduledDate, booking?.scheduledTime,
    booking?.durationMinutes, definition?.calendarMeeting?.eventKey, definition?.calendarMeeting?.meetingLink, definition?.reviewRevision]);
  const [saved, setSaved] = useState<{ key: string; session: AutomaticReviewSession | null; error?: string }>();
  useEffect(() => {
    if (!id) return;
    const controller = new AbortController();
    let timer: number;
    const read = async () => {
      if (controller.signal.aborted) return;
      try {
        const { session } = await fetchAutomaticReviewSession(id, controller.signal);
        if (controller.signal.aborted) return;
        setSaved({ key, session });
        if (!session?.poll) return;
      } catch (error) {
        if (controller.signal.aborted) return;
        setSaved({ key, session: null, error: 'The automatic Teams check status could not be loaded.' });
        if ([401, 403, 404, 409].includes((error as { status?: number })?.status || 0)) return;
      }
      timer = window.setTimeout(read, 60_000);
    };
    void Promise.resolve().then(read);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [id, key]);
  return saved?.key === key ? saved : undefined;
}
