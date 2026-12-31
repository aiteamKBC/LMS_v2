import { useEffect, useRef, useState, type MutableRefObject } from 'react';
import { checkpointTimeTracking, resumeTimeTracking, startTimeTracking, type TimeTrackingSession, type TrackingCountingMode } from '@/api/timeTracking';
import type { LearnerKind } from '@/api/learnerDetail';
import { startActivityClock } from '@/lib/activityClock';
import {
  canResumeActivityTimer,
  readActivityTimer,
  saveActivityTimerElapsed,
  saveActivityTimerSession,
} from '@/lib/activityTimer';
import { flushRewardObservations, observeRewardInterval } from '@/lib/rewardTracking';
import { timingSessionExpired } from '@/lib/timingRecovery';
import { ownedClockLease } from '@/lib/ownedTiming';

const startingSessions = new Map<string, Promise<TimeTrackingSession>>();

/**
 * The learner's measured study time for one activity: the per-activity draft
 * kept on this device, the server-signed tracking session and its live clock.
 *
 * Shared by Tab View's activity page and Studio's Reading Room. Both views use
 * the same `activityTimerStorageKey`, so switching view resumes one draft
 * instead of starting a second count. Completion stays with the caller.
 */
export function useActivityTimerState(timerStorageKey: string) {
  const [wallElapsed, setWallElapsed] = useState(
    () => readActivityTimer(timerStorageKey)?.elapsedSeconds ?? 0,
  );
  const elapsedRef = useRef(wallElapsed);
  elapsedRef.current = wallElapsed;
  const [expiredTiming, setExpiredTiming] = useState(false);
  const [timingSyncError, setTimingSyncError] = useState<string | null>(null);
  const timerRef = useRef<ReturnType<typeof startActivityClock> | null>(null);
  const timerRemainder = useRef({ milliseconds: 0 });
  const trackingSessionRef = useRef<TimeTrackingSession | null>(null);
  const trackingPromiseRef = useRef<Promise<TimeTrackingSession> | null>(null);
  const legacyNotice = timerStorageKey.startsWith('learner_activity_timer:v2:')
    && readActivityTimer(timerStorageKey.replace('learner_activity_timer:v2:', 'learner_activity_timer:v1:'))
    ? 'Your earlier timing draft is retained for separate review. New study time starts from zero.' : null;
  return {
    wallElapsed, setWallElapsed, elapsedRef,
    expiredTiming, setExpiredTiming,
    timingSyncError: timingSyncError || legacyNotice, setTimingSyncError,
    timerRef, timerRemainder, trackingSessionRef, trackingPromiseRef,
  };
}

export type ActivityTimerState = ReturnType<typeof useActivityTimerState>;

export interface ActivityTimeTrackingOptions {
  timer: ActivityTimerState;
  timerStorageKey: string;
  componentId: string | undefined;
  kind: string | undefined;
  learnerId: string | undefined;
  isVideo: boolean;
  isAudio: boolean;
  trackingMode: TrackingCountingMode;
  /** Start or resume the signed session (Tab View: consuming an attempt it may record). */
  startEnabled: boolean;
  /** Bumped by the caller to request a fresh session after a completion. */
  trackingGeneration: number;
  startRevision?: number;
  /** Checkpoint the persistent session every minute and when back online. */
  syncEnabled: boolean;
  /** The caller's completion is writing; skip background checkpoints. */
  completionInFlightRef: MutableRefObject<boolean>;
  /** Count elapsed time now. Callers own their content-ready and phase gating. */
  clockActive: boolean;
  countInBackground: boolean;
  pauseOnUnload: boolean;
  onError: (message: string) => void;
}

export function useActivityTimeTracking({
  timer, timerStorageKey, componentId, kind, learnerId: id, isVideo, isAudio, trackingMode,
  startEnabled, trackingGeneration, startRevision = 0, syncEnabled, completionInFlightRef, clockActive,
  countInBackground, pauseOnUnload, onError,
}: ActivityTimeTrackingOptions) {
  const { elapsedRef, setWallElapsed, setExpiredTiming, setTimingSyncError, trackingSessionRef, trackingPromiseRef, timerRef, timerRemainder } = timer;
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  const connectionKey = `${timerStorageKey}:${trackingGeneration}:${startRevision}`;
  const [connection, setConnection] = useState<{ key: string; error: string | null } | null>(null);
  const connectionFailed = useRef(false);

  // The server signs this learner/activity start for verification evidence,
  // separately from the Timer/Input duration chosen at completion.
  useEffect(() => {
    if (!startEnabled || !componentId || !kind || !id) return;
    const learnerKind = kind as LearnerKind;
    const activityKind = isVideo ? 'video' : 'component';
    let cancelled = false;
    const connected = () => {
      if (cancelled) return;
      setConnection({ key: connectionKey, error: null });
      if (connectionFailed.current) { connectionFailed.current = false; onErrorRef.current(''); }
    };
    const setSubmitError = (message: string) => {
      connectionFailed.current = true;
      if (!cancelled) setConnection({ key: connectionKey, error: message });
      onErrorRef.current(message);
    };
    setConnection(null);
    trackingSessionRef.current = null;

    const savedTimer = readActivityTimer(timerStorageKey);
    if (!savedTimer && readActivityTimer(timerStorageKey.replace('learner_activity_timer:v2:', 'learner_activity_timer:v1:'))) {
      onErrorRef.current('Your earlier timing draft is retained for separate review. New study time starts from zero.');
    }
    // Audio already counted playback before its session was labelled correctly.
    // Keep a still-valid older session and its saved seconds when resuming.
    if (canResumeActivityTimer(savedTimer, trackingMode)
        || (isAudio && canResumeActivityTimer(savedTimer, 'visible_page'))) {
      const savedSession = savedTimer!.session!;
      if (savedSession.rewardTracking || savedSession.persistent) {
        const resumed = savedSession.persistent
          ? checkpointTimeTracking(savedSession, activityKind, componentId, learnerKind, id, savedTimer!.elapsedSeconds)
          : resumeTimeTracking(savedSession, activityKind, componentId).catch(error => {
            if (!timingSessionExpired(error)) throw error;
            return checkpointTimeTracking(savedSession, activityKind, componentId, learnerKind, id, savedTimer!.elapsedSeconds);
          });
        trackingPromiseRef.current = resumed;
        resumed.then(session => { if (!cancelled) {
          trackingSessionRef.current = session;
          saveActivityTimerSession(timerStorageKey, session);
          const seconds = Math.max(elapsedRef.current, savedTimer!.elapsedSeconds, session.savedSeconds || 0);
          elapsedRef.current = seconds; setWallElapsed(seconds); saveActivityTimerElapsed(timerStorageKey, seconds);
          setExpiredTiming(false); setTimingSyncError(null);
          connected();
        } })
          .catch(error => { if (!cancelled) { setExpiredTiming(true); setSubmitError(error instanceof Error ? error.message : 'Study timing could not synchronize. Your draft is kept.'); } });
      } else {
        trackingSessionRef.current = savedSession;
        trackingPromiseRef.current = Promise.resolve(savedSession);
        connected();
      }
      setWallElapsed(savedTimer!.elapsedSeconds);
      return () => { cancelled = true; };
    }

    // Ask the server to validate and recover older drafts before using them.
    if (savedTimer?.session) {
      // Recover expired legacy drafts under their original signature and ID.
      const pending = checkpointTimeTracking(savedTimer.session, activityKind, componentId, learnerKind, id, savedTimer.elapsedSeconds);
      trackingPromiseRef.current = pending;
      pending.then(session => { if (!cancelled) {
        trackingSessionRef.current = session; saveActivityTimerSession(timerStorageKey, session);
        const seconds = Math.max(elapsedRef.current, savedTimer.elapsedSeconds, session.savedSeconds || 0);
        elapsedRef.current = seconds; setWallElapsed(seconds); saveActivityTimerElapsed(timerStorageKey, seconds);
        setExpiredTiming(false); onErrorRef.current('');
        connected();
      } }).catch(error => { if (!cancelled) { setExpiredTiming(true); setSubmitError(error instanceof Error ? error.message : 'Your time could not sync. Your draft is kept.'); } });
      return () => { cancelled = true; };
    }

    let pending = startingSessions.get(timerStorageKey);
    if (!pending) {
      pending = startTimeTracking(activityKind, componentId, learnerKind, id, trackingMode);
      startingSessions.set(timerStorageKey, pending);
      void pending.finally(() => startingSessions.delete(timerStorageKey)).catch(() => undefined);
    }
    trackingPromiseRef.current = pending;
    pending
      .then((session) => {
        if (!cancelled) {
          trackingSessionRef.current = session;
          saveActivityTimerSession(timerStorageKey, session);
          connected();
        }
      })
      .catch((error) => {
        if (!cancelled) setSubmitError(error instanceof Error ? error.message : 'Could not start activity timing');
      });
    return () => { cancelled = true; };
    // The timer state setters and refs are stable for the component's lifetime.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [startEnabled, componentId, kind, id, isVideo, isAudio, trackingMode, timerStorageKey, trackingGeneration, startRevision]);

  useEffect(() => {
    if (!syncEnabled || !componentId || !kind || !id) return;
    let cancelled = false;
    let busy = false;
    const sync = async () => {
      const session = trackingSessionRef.current || readActivityTimer(timerStorageKey)?.session;
      if (!session?.persistent || busy || completionInFlightRef.current) return;
      busy = true;
      try {
        const restored = await checkpointTimeTracking(session, isVideo ? 'video' : 'component', componentId, kind, id, elapsedRef.current);
        if (cancelled || (trackingSessionRef.current && trackingSessionRef.current.sessionId !== session.sessionId)) return;
        trackingSessionRef.current = restored;
        trackingPromiseRef.current = Promise.resolve(restored);
        saveActivityTimerSession(timerStorageKey, restored);
        setExpiredTiming(false);
        if (restored.rewardTracking) await flushRewardObservations(restored, isVideo ? 'video' : 'component', componentId);
        if (!cancelled) setTimingSyncError(null);
      } catch (error) {
        if (!cancelled) setTimingSyncError(`Your time could not sync. Your draft is kept on this device. ${error instanceof Error ? error.message : 'Retry when connected.'}`);
      }
      finally { busy = false; }
    };
    const interval = setInterval(() => void sync(), 60000);
    window.addEventListener('online', sync);
    return () => { cancelled = true; clearInterval(interval); window.removeEventListener('online', sync); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [syncEnabled, componentId, kind, id, isVideo, timerStorageKey]);

  // Ordinary page content counts only while visible. Media counts while it is
  // genuinely playing, even when the learner switches tab or opens another
  // application. Hidden tabs throttle intervals, so active audio/video uses
  // wall-clock deltas rather than assuming each callback is exactly one second.
  useEffect(() => {
    if (!clockActive) return;
    let cancelled = false;
    let clock: ReturnType<typeof startActivityClock> | null = null;
    let lease: ReturnType<typeof ownedClockLease> | undefined;
    const begin = () => { if (cancelled) return;
      const session = trackingSessionRef.current;
      if (session?.timingProtocol === 1) lease = ownedClockLease(session, error => onErrorRef.current(error.message));
      clock = startActivityClock({
      onActive: lease?.active,
      waitForActive: !(isVideo && session?.playbackPrepared),
      onError: error => onErrorRef.current(error.message),
      onInterval: (start, end) => {
        try { observeRewardInterval(trackingSessionRef.current, start, end); }
        catch { onErrorRef.current('Your measured-time draft could not be saved. Keep this page open and retry saving.'); }
      },
      countInBackground,
      pauseOnUnload,
      remainder: timerRemainder.current,
      onElapsed: (increment) => {
        // Another mounted view may have advanced this shared draft while this
        // clock was paused. Add this interval to the latest saved total, rather
        // than overwriting it with this view's stale mount-time snapshot.
        const next = Math.max(elapsedRef.current, readActivityTimer(timerStorageKey)?.elapsedSeconds ?? 0) + increment;
        elapsedRef.current = next;
        // Persist synchronously: React may ignore a state update during unmount.
        saveActivityTimerElapsed(timerStorageKey, next);
        setWallElapsed(next);
      },
    });
    timerRef.current = clock;
    };
    if (trackingSessionRef.current) begin();
    else if (startEnabled && trackingPromiseRef.current) {
      void trackingPromiseRef.current.then(session => {
        if (cancelled) return;
        trackingSessionRef.current = session;
        begin();
      }).catch(error => onErrorRef.current(error instanceof Error ? error.message : 'Study timing could not reconnect.'));
    } else begin();
    return () => {
      cancelled = true;
      clock?.stop();
      lease?.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clockActive, countInBackground, pauseOnUnload, timerStorageKey, startEnabled, trackingGeneration]);

  // Prepare the signed video session before mounting a playable player. This
  // prevents playback before there is a server time window to verify it against.
  const needsVideoConnection = isVideo && startEnabled;
  return {
    preparingVideo: needsVideoConnection && connection?.key !== connectionKey,
    videoConnectionError: needsVideoConnection && connection?.key === connectionKey ? connection.error : null,
  };
}
