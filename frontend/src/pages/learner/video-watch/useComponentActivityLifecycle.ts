import { optionalVideoTimePrompt } from '@/utils/activityPlan';
import { flushOwnedTiming } from '@/lib/ownedTiming';
import { archiveTimingDraft, timingSessionExpired } from '@/lib/timingRecovery';
import { useManualTimeConfirmation } from '@/hooks/useManualTimeConfirmation';
import { countedActivityTime, activityTimeIssue, type ActivityTimeChoice } from '@/lib/activityTimeDecision';
import { flushRewardObservations, clearRewardObservations, REWARDS_UNAVAILABLE_NOTICE } from '@/lib/rewardTracking';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { fetchLearnerDetail, type LearnerDetail, type LearnerKind, type LearnerKsbItem } from '@/api/learnerDetail';
import { subscribeLearnerReadInvalidation } from '@/api/learnerRead';
import { markingVerdict } from '@/lib/markingVerdict';
import { submitVideoProgress } from '@/api/videos';
import { submitComponentProgress } from '@/api/components';
import { checkpointTimeTracking, type TrackingCountingMode } from '@/api/timeTracking';
import { type EvidencePreview } from '@/components/feature/EvidenceFilesButton';
import { buildLearnerJourney, componentTypeMeta, componentContentKind, componentNoun, hasComponentContent, isOpenableComponent, formatHoursMinutes, componentCriteria, componentRequiresEvidence, completedComponentIds, isComponentComplete, isMonthlyAssignment, type JourneyComponent } from '@/utils/learnerJourney';
import { fetchEvidence, getEvidenceDownloadUrl, deleteEvidence, type EvidenceRecord } from '@/api/evidence';
import { formatClock, formatRecordedClock, parseClockSeconds } from '@/components/feature/ReflectionWindow.helpers';
import { parseVideoUrl } from '@/components/feature/VideoPlayer';
import { rememberLearner } from '@/hooks/useMyLearner';
import { useLearnerWorkspaceAccess } from '@/hooks/useLearnerWorkspaceAccess';
import { activityTimerStorageKey, canResumeActivityTimer, clearActivityTimer, readActivityTimer, saveActivityTimerSession } from '@/lib/activityTimer';
import { useComponentAccessWindow } from '@/hooks/useComponentAccessWindow';
import { CompletionValidationError, type WorkingRuleReason } from '@/lib/completionValidation';
import { isNavigableComponent, placeActivity, weekDisplayLabel, type ActivityPlacement } from './weekPreview';
import { componentRoute } from './componentRoute';
import { useActivityTimeTracking, useActivityTimerState } from './useActivityTimeTracking';
import { useSavedAssignmentAccess } from './useSavedAssignmentAccess';

/** Canonical activity lifecycle shared by Tab View and Studio. Business rules are unchanged. */
type Phase = 'consume' | 'time-entry' | 'reflection-choice' | 'reflect' | 'lecture-reflect' | 'confirm';

export type TimeSource = 'timer' | 'input';

interface DoneRecord { activityKey: string; componentId: string; timeTaken: string | null }

interface FoundContext extends ActivityPlacement {
  component: JourneyComponent;
}

interface TimedCompletion {
  submittedAt?: string | null;
  timeTaken?: string | null;
  passed?: boolean | null;
  retakeTimeChoice?: ActivityTimeChoice | 'keep' | 'new';
}

export function completionTimeFor(component: JourneyComponent, detail: LearnerDetail | null): string | null {
  let records: TimedCompletion[] = [];
  if (component.isQuiz) {
    records = (component.quizAttempts || []).filter((attempt) => attempt.passed);
  } else if (component.componentId && componentContentKind(component.type) === 'video') {
    records = (detail?.videoProgress || []).filter(
      (entry) => entry.componentId === component.componentId && entry.passed !== false,
    );
  } else if (component.componentId) {
    records = (detail?.componentProgress || []).filter(
      (entry) => entry.componentId === component.componentId && entry.passed !== false,
    );
  }

  return records.length ? formatClock(countedActivityTime(records)) : null;
}

function locate(detail: LearnerDetail | null, componentId: string, completedIds: Set<string>): FoundContext | null {
  const placement = placeActivity(detail, { componentId }, completedIds);
  const component = placement?.weekComponents.find((c) => c.componentId === componentId);
  return placement && component ? { ...placement, component } : null;
}

export function nextActivityRoute(detail: LearnerDetail | null, currentComponentId: string | undefined, kind: string | undefined, id: string | undefined): { href: string; label: string } | null {
  if (!detail || !currentComponentId || !kind || !id) return null;
  const journey = buildLearnerJourney(detail);
  const ordered = journey.flatMap((module) => (
    module.weeks.flatMap((week, index) => (
      week.components.map((component) => ({ module: module.module, week: week.week, weekLabel: weekDisplayLabel(module.weeks, index), component }))
    ))
  ));
  const currentIndex = ordered.findIndex((item) => item.component.componentId === currentComponentId);
  if (currentIndex < 0) return null;
  const next = ordered
    .slice(currentIndex + 1)
    .find((item) => hasComponentContent(item.component) && isNavigableComponent(item.component));
  if (!next) return null;
  const meta = componentTypeMeta(next.component.title);
  return {
    href: componentRoute(kind, id, next.component, next.module, next.week),
    label: `${meta.detail || meta.label} · ${next.weekLabel} · ${next.module}`,
  };
}

export function useComponentActivityLifecycle(identity?: { kind: string; id: string; componentId: string; readOnly?: boolean; timingPaused?: boolean; presentationOnly?: boolean }) {
  const studioPresentation = identity?.presentationOnly === true;
  const params = useParams<{ kind: string; id: string; componentId: string }>();
  const { kind, id, componentId } = identity ?? params;
  const timerStorageKey = activityTimerStorageKey(kind, id, componentId);
  const [readyContent, setReadyContent] = useState<{ key: string } | null>(null);
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  useEffect(() => { if (!identity?.readOnly) rememberLearner(kind, id); }, [kind, id, identity?.readOnly]);
  // Reachable by URL even now the plan rows are inert for a staff viewer.
  // Completing the component here would be recorded as the learner's own work.
  const { canProgress: workspaceCanProgress } = useLearnerWorkspaceAccess(id);
  const canProgress = workspaceCanProgress && !identity?.readOnly;
  // Scoped to this component's cohort, so the dialog only ever refuses this
  // learner's own college closures.
  const componentAccess = useComponentAccessWindow(componentId);

  const [detail, setDetail] = useState<LearnerDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadRevision, setLoadRevision] = useState(0);

  const [phase, setPhase] = useState<Phase>('consume');
  // Real playback state (video only), driven by the player.
  const [realDuration, setRealDuration] = useState<number | null>(null);
  const [playerPlaying, setPlayerPlaying] = useState(false);
  const [unsupported, setUnsupported] = useState(false); // no player progress events → wall-clock
  // Shared with Studio's Reading Room: one device draft per learner activity.
  const activityTimer = useActivityTimerState(timerStorageKey);
  const {
    wallElapsed, setWallElapsed, elapsedRef, expiredTiming, setExpiredTiming,
    timingSyncError, setTimingSyncError, timerRef, timerRemainder, trackingSessionRef, trackingPromiseRef,
  } = activityTimer;
  const [manualTimeSeconds, setManualTimeSeconds] = useState<number | null>(null);
  const { confirmTime, timeConfirmation } = useManualTimeConfirmation();
  const confirmedManualTime = useRef<number | null>(null);
  useEffect(() => { confirmedManualTime.current = null; }, [manualTimeSeconds, componentId, kind, id]);
  const [recordingWatchSeconds, setRecordingWatchSeconds] = useState(0);
  const [timeSource, setTimeSource] = useState<TimeSource>('timer');
  // Opened only by a server refusal of the Finish click; null while learning.
  const [correction, setCorrection] = useState<{ reason: WorkingRuleReason | ''; holidayName: string } | null>(null);
  const [correctionError, setCorrectionError] = useState('');
  // The reflection the learner already gave, replayed with their declared
  // instant so Final Submit does not ask for it again.
  const lastReflectionRef = useRef<{ ksbs: string[]; feedback: string; reportedTime: string; assignmentTopicId?: string; timeTakenSeconds?: number; timeEntrySource?: 'timer' | 'input' }>({
    ksbs: [], feedback: '', reportedTime: '',
  });
  const lastReflectionSkippedRef = useRef(false);
  const [submitting, setSubmitting] = useState(false);
  const [recoveringTiming, setRecoveringTiming] = useState(false);
  const [timingNotice, setTimingNotice] = useState('');
  const recoveryInFlight = useRef(false);
  useEffect(() => { setExpiredTiming(false); setTimingNotice(''); }, [timerStorageKey, setExpiredTiming]);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [record, setRecord] = useState<DoneRecord | null>(null);
  const [lectureReflectionSaved, setLectureReflectionSaved] = useState<{ activityKey: string; version: number; addedSeconds: number; timeChoice?: string } | null>(null);
  const [reflectionInitialTab, setReflectionInitialTab] = useState<'learning' | 'otjh'>('learning');
  const [repeating, setRepeating] = useState(false);
  const [retakeOpen, setRetakeOpen] = useState(false);
  const [timeDecision, setTimeDecision] = useState<{ choice: ActivityTimeChoice; reason: string; previousSeconds: number } | null>(null);
  const [timeLimitIssue, setTimeLimitIssue] = useState('');
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const [rewardNotice, setRewardNotice] = useState('');
  // Bumped by the uploader so the criteria panel re-checks after an upload.
  const [evidenceVersion, setEvidenceVersion] = useState(0);
  const [evidenceFiles, setEvidenceFiles] = useState<EvidenceRecord[]>([]);
  const [pendingEvidenceFileName, setPendingEvidenceFileName] = useState<string | null>(null);
  const [confirmingEvidenceRemoval, setConfirmingEvidenceRemoval] = useState(false);
  const [removingEvidence, setRemovingEvidence] = useState(false);
  const [evidencePreview, setEvidencePreview] = useState<EvidencePreview | null>(null);
  const evidenceInputId = useId();
  const completionInFlightRef = useRef(false);
  const [trackingGeneration, setTrackingGeneration] = useState(0);
  const currentTimingKeyRef = useRef(timerStorageKey);
  currentTimingKeyRef.current = timerStorageKey;

  // React Router can reuse this page while only the component id changes.
  // Restore the independently saved counter for the newly selected activity.
  useEffect(() => {
    setPhase('consume');
    setRecord(null);
    setRepeating(false);
    setRetakeOpen(false); setTimeDecision(null); setTimeLimitIssue('');
    setRefreshError(null);
    setRewardNotice('');
    setSubmitError(null);
    setPlayerPlaying(false);
    setUnsupported(false);
    setRealDuration(null);
    setWallElapsed(readActivityTimer(timerStorageKey)?.elapsedSeconds ?? 0);
    timerRemainder.current.milliseconds = 0;
    setManualTimeSeconds(null);
    setRecordingWatchSeconds(0);
    setTimeSource('timer');
    setCorrection(null);
    setCorrectionError('');
    setPendingEvidenceFileName(null);
    setEvidenceFiles([]);
    setEvidencePreview(null);
    // A pending "Remove this file?" must not survive onto the next activity.
    setConfirmingEvidenceRemoval(false);
  }, [timerStorageKey, setWallElapsed, timerRemainder]);

  useEffect(() => {
    if ((kind !== 'commercial' && kind !== 'apprenticeship') || !id) {
      setLoadError('Unknown learner.');
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    fetchLearnerDetail(kind as LearnerKind, id, { componentId, studioPresentation, ...(loadRevision ? { revalidate: true } : {}) })
      .then((d) => { if (!cancelled) setDetail(d); })
      .catch((e) => { if (!cancelled) setLoadError(e instanceof Error ? e.message : 'Could not load component'); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [kind, id, componentId, loadRevision, studioPresentation]);

  // Keep completion state derived from the same progress records used by the
  // learner journey. This is also needed by the sidebar's done counts.
  const completedIds = useMemo(() => {
    const ids = completedComponentIds(detail);
    // A successful save stays visible even if the subsequent refresh fails.
    if (record?.activityKey === timerStorageKey) ids.add(record.componentId);
    return ids;
  }, [detail, record, timerStorageKey]);
  const ctx = useMemo(
    () => (componentId ? locate(detail, componentId, completedIds) : null),
    [detail, componentId, completedIds],
  );
  const component = ctx?.component ?? null;
  const recordedEvent = Boolean(component?.recordingSeriesId && component.recordingSessionNumber && component.recordingDate);
  const contentReadyKey = `${timerStorageKey}:${component?.resourceUrl || ''}`;
  // A cached preview can load before passive cleanup runs. Give each visit a
  // fresh identity instead of clearing an already received readiness event.
  const previewInstance = useMemo(() => ({ key: contentReadyKey }), [contentReadyKey]);
  const currentPreview = useRef(previewInstance);
  currentPreview.current = previewInstance;
  const onContentReady = useCallback(() => {
    if (currentPreview.current === previewInstance) setReadyContent(previewInstance);
  }, [previewInstance]);
  // Where this activity stands with the coach. Only meaningful for an activity
  // the author sent for validation: everything else is finished when the
  // learner completes it. Without this the page said "Ready to complete" on
  // work that had already been submitted and rejected.
  const marking = componentId ? detail?.componentMarkingStatus?.[componentId] : undefined;
  // Driven by whether the work was actually submitted, not by the component's
  // validation flag. A coach can review anything a learner hands in, and most
  // reflection components carry no flag — gating on it hid a rejection with
  // 692 characters of feedback behind a "Ready to complete" banner.
  const verdict = markingVerdict(marking?.status);
  const meta = component ? componentTypeMeta(component.title) : null;
  const learnerKsbs: LearnerKsbItem[] = detail?.ksbs ?? [];

  const contentKind = componentContentKind(component?.type);
  const waitsForPreview = contentKind === 'reading' || (contentKind === 'slides' && Boolean(component?.resourceUrl));
  const isVideo = contentKind === 'video';
  const isAudio = contentKind === 'audio';
  // Live sessions and assignments use learner-entered time instead of exposing
  // a page timer. The signed session still runs invisibly so the server can cap
  // and verify the submitted duration.
  const isLiveSession = (component?.type || '').trim().toLowerCase().replace(/[\s-]+/g, '_') === 'live_session';
  const liveSessionTimeLocked = isLiveSession && component?.liveSessionAccess?.open !== true;
  const canUseComponent = canProgress && componentAccess.open;
  const canRecordTime = canUseComponent && !liveSessionTimeLocked;
  const timeLockMessage = component?.liveSessionAccess?.message || 'Time entry opens after the session ends and its recording is ready to watch.';
  useEffect(() => {
    if ((!recordedEvent && !isLiveSession) || (kind !== 'commercial' && kind !== 'apprenticeship') || !id || !componentId) return;
    let disposed = false;
    let sequence = 0;
    const refresh = () => {
      const current = ++sequence;
      // A saved watch report can complete this activity. Keep the player and
      // its position mounted while refreshing the server-owned completion.
      // This is a read responding to invalidation, not another mutation. A
      // forced read invalidates again and synchronously re-enters this listener.
      void fetchLearnerDetail(kind, id, { componentId, studioPresentation, revalidate: true }).then(updated => {
        if (!disposed && current === sequence) {
          setDetail(updated);
          setRefreshError(null);
        }
      }).catch(() => {
        if (!disposed && current === sequence) setRefreshError('Lecture completion could not refresh. Refresh the page to reload it.');
      });
    };
    const unsubscribe = subscribeLearnerReadInvalidation(refresh);
    const interval = liveSessionTimeLocked ? window.setInterval(refresh, 30_000) : undefined;
    if (liveSessionTimeLocked) window.addEventListener('focus', refresh);
    return () => { disposed = true; unsubscribe(); window.clearInterval(interval); window.removeEventListener('focus', refresh); };
  }, [kind, id, componentId, recordedEvent, isLiveSession, liveSessionTimeLocked, studioPresentation]);
  const hasActivityPanel = isVideo || isLiveSession;
  // Every assignment uses the eight-step monthly submission, regardless of
  // legacy author flags elsewhere in the learner's plan.
  const isAssignment = isMonthlyAssignment(component, detail?.components);
  const isPlainAssignment = !isAssignment && componentRequiresEvidence(component?.type);
  const completed = !!component && isComponentComplete(component, completedIds);
  const attendedLecture = isLiveSession && component?.liveSessionLearning?.attendance === 'present';
  const recordingAttempt = isAssignment || (!attendedLecture && (!completed || repeating));
  const nextActivity = useMemo(() => nextActivityRoute(detail, componentId, kind, id), [detail, componentId, kind, id]);
  const hasFixedLiveCredit = isLiveSession && detail?.componentProgress?.some(
    entry => entry.componentId === componentId && entry.timeTrackingSource === 'completed_live_session' && entry.passed !== false,
  );
  const completedTime = hasFixedLiveCredit && component
    ? completionTimeFor(component, detail)
    : record?.activityKey === timerStorageKey
    ? formatRecordedClock(record.timeTaken)
    : component ? completionTimeFor(component, detail) : null;
  const liveSessionRetakeLocked = isLiveSession && (
    liveSessionTimeLocked || attendedLecture || component?.attendanceCompleted === true || (parseClockSeconds(completedTime) ?? 0) >= 150 * 60
  );
  const noun = componentNoun(component?.type);
  // An assigned live session always has a useful read-only interface, including
  // the explicit unscheduled state. Do not let generic content availability hide it.
  const contentOpenable = component
    ? (isLiveSession && !!component.componentId) || isOpenableComponent(component) || (isAssignment && !!component.componentId)
    : false;
  const savedAssignment = useSavedAssignmentAccess(kind, id, componentId, isAssignment && !contentOpenable && canUseComponent);
  const openable = contentOpenable || savedAssignment.status === 'available';

  // Approved evidence uploaded for this component. Owned here (not inside the
  // uploader) because the completion gate depends on it.
  const [evidenceCount, setEvidenceCount] = useState(0);
  const needsEvidence = componentRequiresEvidence(component?.type);
  const usesManualTimeOnly = isLiveSession || needsEvidence;
  const manualTimeMissing = usesManualTimeOnly && (manualTimeSeconds == null || manualTimeSeconds <= 0);

  useEffect(() => {
    if (usesManualTimeOnly) setTimeSource('input');
  }, [usesManualTimeOnly]);

  useEffect(() => {
    // Only assignments collect evidence — nothing to look up elsewhere.
    if (!needsEvidence || !kind || !id || !componentId) return;
    let cancelled = false;
    fetchEvidence(kind as LearnerKind, id, { sectionRef: componentId })
      .then((rows) => {
        if (!cancelled) {
          setEvidenceFiles(rows);
          setEvidenceCount(rows.filter((r) => r.status === 'approved').length);
        }
      })
      .catch(() => { /* the criteria panel just shows 0; the server re-checks on submit */ });
    return () => { cancelled = true; };
  }, [needsEvidence, kind, id, componentId, evidenceVersion]);

  const criteria = component ? componentCriteria(component, evidenceCount) : null;
  const finishDisabled = !canRecordTime || (!!criteria && !criteria.met) || (!isLiveSession && manualTimeMissing);

  const moduleTitle = ctx?.moduleTitle ?? searchParams.get('module') ?? '';
  const weekTitle = ctx?.weekTitle ?? searchParams.get('week') ?? '';
  const weekLabel = ctx?.weekLabel ?? weekTitle;
  const backHref = kind && id ? `/workspace/learner/${kind}/${id}/dashboard` : '/workspace/learner/dashboard';


  // A quiz component has nowhere to show its questions — the quiz page owns
  // that. Reaching this page for one (a direct link, a bookmark, the sidebar
  // before its quiz was linked) would otherwise show the generic "complete this
  // activity" card instead of the quiz.
  const linkedQuizId = component?.isQuiz ? component.quizMeta?.quizId ?? null : null;
  useEffect(() => {
    if (linkedQuizId == null || !kind || !id) return;
    navigate(
      `/learner/quiz/${kind}/${id}/${linkedQuizId}`
      + `?module=${encodeURIComponent(moduleTitle)}&week=${encodeURIComponent(weekTitle)}`,
      { replace: true },
    );
  }, [linkedQuizId, kind, id, moduleTitle, weekTitle, navigate]);

  const parsed = useMemo(() => (isVideo && component?.videoUrl ? parseVideoUrl(component.videoUrl) : null), [isVideo, component?.videoUrl]);
  const pageTitle = decodeInlineText(meta?.detail || meta?.label || 'Activity');
  const activityEvidenceContext: EvidenceContext | null = component
    && componentId
    && id
    && (kind === 'commercial' || kind === 'apprenticeship')
    ? {
        kind,
        learnerId: id,
        componentId,
        onUploaded: (files) => {
          setEvidenceFiles(files);
          setEvidenceVersion((version) => version + 1);
          // Also fires when a file is removed, and the optimistic label set at
          // file-choice time would otherwise keep naming a file that is gone.
          if (files.length === 0) setPendingEvidenceFileName(null);
        },
        trainingPlanDetails: {
          moduleId: component.moduleId ?? null,
          moduleTitle: moduleTitle || null,
          weekId: component.weekId ?? null,
          weekTitle: weekTitle || null,
          componentId,
          componentTitle: pageTitle,
          componentType: component.type || null,
        },
      }
    : null;
  const visibleEvidenceFile = evidenceFiles[0] ?? null;
  const evidenceFileLabel = pendingEvidenceFileName || visibleEvidenceFile?.filename || null;
  const evidenceFileStatus = visibleEvidenceFile?.status || (pendingEvidenceFileName ? 'pending' : null);
  // Deleting the stored file and letting the control fall back to its upload
  // state *is* the reupload path — there is no separate replace call.
  const removeEvidenceFile = async (fileId: string) => {
    setSubmitError(null);
    setRemovingEvidence(true);
    try {
      await deleteEvidence(kind as LearnerKind, id || '', fileId);
      setPendingEvidenceFileName(null);
      setConfirmingEvidenceRemoval(false);
      // Bumping the version re-runs the fetch effect above, which is what keeps
      // `evidenceCount` — and so the criteria gate and the Finish button — in
      // step. Setting the file list here directly would leave that count stale.
      setEvidenceVersion((version) => version + 1);
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : 'Could not remove the evidence file.');
    } finally {
      setRemovingEvidence(false);
    }
  };

  const openEvidenceFile = async (file: EvidenceRecord) => {
    try {
      const url = await getEvidenceDownloadUrl(kind as LearnerKind, id || '', file.id);
      setEvidencePreview({ file, url });
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : 'Could not open the evidence file.');
    }
  };

  // Non-video content has no player progress → run the wall-clock.
  useEffect(() => { if (component && !isVideo) setUnsupported(true); }, [component, isVideo]);

  // Seeking changes the playhead/duration metadata, but cannot add watched time.
  const elapsedSeconds = wallElapsed;
  const submittedTimeSeconds = usesManualTimeOnly
    ? manualTimeSeconds ?? 0
    : timeSource === 'input' && manualTimeSeconds != null
      ? manualTimeSeconds
      : elapsedSeconds;
  // Planned time in the reflection window: always the component's
  // authored expected_otjh (its OTJ hours) when set, so "the planned time"
  // means the same thing for every component type in the training plan.
  // Falls back to the real video length / authored duration only when no
  // expected_otjh was set for this component.
  // The planned time as a number of hours, from whichever source is authoritative
  // for this component. Every branch converts to hours here so the reflection
  // window is never handed a value whose unit depends on where it came from:
  // expected_otjh is already hours, a real video length is seconds, and an
  // authored duration is minutes.
  const plannedHours =
    component?.expectedOtjh != null && component.expectedOtjh > 0
      ? component.expectedOtjh
      : isVideo && realDuration !== null
        ? realDuration / 3600
        : component?.durationMinutes
          ? component.durationMinutes / 60
          : null;

  // Shown to the learner. Rendered from the hours above rather than from each
  // source's own units, so "Planned time" reads as hours-and-minutes ("1h 42m")
  // everywhere instead of switching to an HH:MM:SS clock for videos — which is what
  // made a 1h42m video look like 102 hours.
  const plannedTimeLabel = plannedHours != null ? formatHoursMinutes(plannedHours) : '';

  const trackingMode: TrackingCountingMode = isVideo || isAudio
    ? 'active_playback'
    : 'visible_page';

  // Signed session start/resume, background checkpoints and the live clock
  // are shared with Studio's Reading Room (see useActivityTimeTracking).
  // Downloading/parsing a document is not study time; wait for its first page.
  const activeMedia = isVideo || isAudio;
  const { preparingVideo, videoConnectionError } = useActivityTimeTracking({
    timer: activityTimer, timerStorageKey, componentId, kind, learnerId: id, isVideo, isAudio, trackingMode,
    startEnabled: phase === 'consume' && recordingAttempt && openable && canRecordTime,
    trackingGeneration,
    startRevision: loadRevision,
    syncEnabled: recordingAttempt && canRecordTime,
    completionInFlightRef,
    clockActive: !identity?.timingPaused && phase === 'consume' && !retakeOpen && recordingAttempt && canRecordTime && !expiredTiming
      && !(waitsForPreview && (loading || Boolean(loadError) || !openable || readyContent !== previewInstance))
      && (activeMedia ? playerPlaying : (unsupported || playerPlaying)),
    countInBackground: activeMedia,
    pauseOnUnload: contentKind === 'reading',
    onError: message => setSubmitError(message || null),
  });

  const restartTiming = async () => {
    if (recoveryInFlight.current || !componentId || !kind || !id || !canRecordTime) return;
    recoveryInFlight.current = true; setRecoveringTiming(true);
    try {
      const saved = readActivityTimer(timerStorageKey);
      archiveTimingDraft(timerStorageKey, trackingSessionRef.current || saved?.session || null,
        Math.max(elapsedRef.current, saved?.elapsedSeconds || 0), { reflection: lastReflectionRef.current, manualTimeSeconds, timeSource });
      const previous = trackingSessionRef.current || saved?.session;
      if (!previous) throw new Error('Your timing draft is unavailable. Keep this page open and contact support.');
      const session = await checkpointTimeTracking(previous, isVideo ? 'video' : 'component', componentId, kind, id,
        Math.max(elapsedRef.current, saved?.elapsedSeconds || 0));
      if (currentTimingKeyRef.current !== timerStorageKey) return;
      const seconds = Math.max(elapsedRef.current, saved?.elapsedSeconds || 0, session.savedSeconds || 0);
      localStorage.setItem(timerStorageKey, JSON.stringify({ session, elapsedSeconds: seconds }));
      trackingSessionRef.current = session; trackingPromiseRef.current = Promise.resolve(session);
      elapsedRef.current = seconds; setWallElapsed(seconds);
      setExpiredTiming(false); setSubmitError(null);
      setTimingSyncError(null);
      setTimingNotice('Your time has been restored. Your reflection and entered time are kept. You can finish the activity.');
    } catch (error) { setSubmitError(error instanceof Error ? error.message : 'Could not restore your timing session. Your draft is kept.'); }
    finally { recoveryInFlight.current = false; setRecoveringTiming(false); }
  };


  const finishConsuming = () => {
    if (!recordingAttempt || !canRecordTime) return;
    timerRef.current?.stop();
    if (optionalVideoTimePrompt(component, submittedTimeSeconds)) {
      // Embedded players may not report playback; ask for actual study time.
      setTimeSource('input');
      setPhase('time-entry');
      return;
    }
    if (isLiveSession && manualTimeMissing) {
      setPhase('time-entry');
      return;
    }
    if (component?.reflectionRequired === false) {
      setPhase('confirm');
      return;
    }
    setPhase('reflection-choice');
  };

  const confirmCompletion = () => {
    if (!component || !canRecordTime) return;
    if (manualTimeMissing) return;
    if (timeSource === 'input') confirmedManualTime.current = submittedTimeSeconds;
    if (phase === 'time-entry' && component.reflectionRequired !== false) {
      setPhase('reflection-choice');
      return;
    }
    void finalizeSubmit({
      ksbs: (component.ksbMappings || []).map(mapping => mapping.code),
      feedback: '',
      reportedTime: `${submittedTimeSeconds / 60} minutes`,
    }, { manualTimeConfirmed: true });
  };

  const finishLectureReflection = async (reflection: { additionalReflectionSeconds?: number; reflectionTimeChoice?: string }) => {
    const savedActivityKey = timerStorageKey;
    if (!kind || !id || !componentId || currentTimingKeyRef.current !== savedActivityKey) return;
    setLectureReflectionSaved(current => ({ activityKey: savedActivityKey, version: (current?.version || 0) + 1,
      addedSeconds: reflection.additionalReflectionSeconds || 0, timeChoice: reflection.reflectionTimeChoice }));
    setPhase('consume');
    setRefreshError(null);
    try {
      const refreshed = await fetchLearnerDetail(kind as LearnerKind, id, { componentId, studioPresentation, force: true });
      if (currentTimingKeyRef.current === savedActivityKey) setDetail(refreshed);
    } catch {
      if (currentTimingKeyRef.current === savedActivityKey) {
        setRefreshError('Your reflection was submitted. Refresh the page to reload its review status.');
      }
    }
  };

  const finalizeSubmit = async (
    reflection: { ksbs: string[]; feedback: string; reportedTime: string; assignmentTopicId?: string; timeTakenSeconds?: number; timeEntrySource?: 'timer' | 'input' },
    options: { rethrow?: boolean; skipReflection?: boolean; declaredCompletedAt?: string; manualTimeConfirmed?: boolean } = {},
  ) => {
    if (!component || !componentId || !kind || !id || completionInFlightRef.current || !canRecordTime) return;
    // Working-time rules stay on the server. The learner can press Finish anytime;
    // the server judges the instant and refuses with a 409 that has written
    // nothing, which opens the correction dialog below.
    const declared = options.declaredCompletedAt ?? null;
    const finalTimeSeconds = reflection.timeTakenSeconds ?? submittedTimeSeconds;
    const finalTimeSource = reflection.timeEntrySource ?? timeSource;
    const limitIssue = !isAssignment ? activityTimeIssue(timeDecision?.previousSeconds ?? 0, finalTimeSeconds, timeDecision?.choice) : '';
    if (limitIssue) { setTimeLimitIssue(limitIssue); return; }
    lastReflectionRef.current = reflection;
    lastReflectionSkippedRef.current = options.skipReflection === true;
    completionInFlightRef.current = true;
    setSubmitting(true);
    setSubmitError(null);
    if (declared) setCorrectionError('');
    setRefreshError(null);
    try {
      if (finalTimeSource === 'input' && !options.manualTimeConfirmed && confirmedManualTime.current !== finalTimeSeconds
        && !await confirmTime(finalTimeSeconds)) {
        setPhase('consume');
        requestAnimationFrame(() => document.querySelector<HTMLInputElement>('[aria-label="Hours spent"]')?.focus());
        return;
      }
      if (finalTimeSource === 'input') confirmedManualTime.current = finalTimeSeconds;
      let tracking = trackingSessionRef.current || await trackingPromiseRef.current;
      if (!tracking) throw new Error('Activity timing did not start. Reopen the activity and try again.');
      if (currentTimingKeyRef.current !== timerStorageKey) return;
      // A start that resolves after leaving consume must survive a failed checkpoint.
      trackingSessionRef.current = tracking;
      saveActivityTimerSession(timerStorageKey, tracking);
      if (tracking.persistent || !canResumeActivityTimer({ session: tracking, elapsedSeconds: elapsedRef.current }, tracking.countingMode)) {
        tracking = await checkpointTimeTracking(tracking, isVideo ? 'video' : 'component', componentId, kind, id, elapsedRef.current)
          .catch(error => { setExpiredTiming(true); throw error; });
        trackingSessionRef.current = tracking;
        saveActivityTimerSession(timerStorageKey, tracking);
      }
      let rewardsUnavailable = tracking.rewardTracking === false;
      if (tracking.timingProtocol === 1) await flushOwnedTiming(tracking, false);
      if (tracking.rewardTracking && finalTimeSource === 'timer') {
        rewardsUnavailable = await flushRewardObservations(tracking,isVideo?'video':'component',componentId, Boolean(tracking.persistent)) === 'not_enabled';
      }
      if (isVideo) {
        const res = await submitVideoProgress(componentId, kind as 'commercial' | 'apprenticeship', id, {
          week: weekTitle || null, module: moduleTitle || null,
          startedAt: tracking.startedAt, timeTakenSeconds: finalTimeSeconds, trackingToken: tracking.trackingToken,
          timeEntrySource: finalTimeSource,
          ...(timeDecision ? { retakeTimeChoice: timeDecision.choice, retakeTimeReason: timeDecision.reason, retakePreviousSeconds: timeDecision.previousSeconds } : {}),
          declaredCompletedAt: declared,
          videoTitle: meta?.detail || meta?.label || 'Video',
          ksbs: reflection.ksbs, feedback: reflection.feedback, reportedTime: reflection.reportedTime,
          skipReflection: options.skipReflection === true,
        });
        setRecord({ activityKey: timerStorageKey, componentId, timeTaken: res.record.countedSeconds != null ? formatClock(res.record.countedSeconds) : res.record.timeTaken });
      } else {
        const res = await submitComponentProgress(componentId, kind as 'commercial' | 'apprenticeship', id, {
          week: weekTitle || null, module: moduleTitle || null,
          startedAt: tracking.startedAt, timeTakenSeconds: finalTimeSeconds, trackingToken: tracking.trackingToken,
          timeEntrySource: finalTimeSource,
          ...(timeDecision && !isAssignment ? { retakeTimeChoice: timeDecision.choice, retakeTimeReason: timeDecision.reason, retakePreviousSeconds: timeDecision.previousSeconds } : {}),
          declaredCompletedAt: declared,
          componentTitle: pageTitle, componentType: component.type || undefined,
          plannedOtjh: plannedTimeLabel,
          ...(reflection.assignmentTopicId ? { assignmentTopicId: reflection.assignmentTopicId } : {}),
          ksbs: reflection.ksbs, feedback: reflection.feedback, reportedTime: reflection.reportedTime,
          skipReflection: options.skipReflection === true,
        });
        setRecord({ activityKey: timerStorageKey, componentId, timeTaken: res.record.countedSeconds != null ? formatClock(res.record.countedSeconds) : res.record.timeTaken });
      }
      setRewardNotice(rewardsUnavailable && ['video', 'audio', 'reading', 'slides'].includes(contentKind)
        ? REWARDS_UNAVAILABLE_NOTICE : '');
      clearRewardObservations(tracking);
      clearActivityTimer(timerStorageKey);
      setWallElapsed(0);
      timerRemainder.current.milliseconds = 0;
      setManualTimeSeconds(null);
      if (reflection.assignmentTopicId) setTrackingGeneration(value => value + 1);
      setTimeSource(usesManualTimeOnly ? 'input' : 'timer');
      setRepeating(false);
      setTimeDecision(null);
      // A refresh failure after a committed completion must not invite the
      // learner to submit the same timing session again.
      const refreshed = await fetchLearnerDetail(kind as LearnerKind, id, { componentId, studioPresentation }).catch(() => {
        setRefreshError('Your completion was saved. Refresh the page to reload the activity list.');
        return detail;
      });
      setDetail(refreshed);
      setPhase('consume');
      // The completion is committed, so any correction dialog has served its
      // purpose and must not linger over the finished activity.
      setCorrection(null);
      setCorrectionError('');
    } catch (e) {
      if (timingSessionExpired(e)) setExpiredTiming(true);
      if (e instanceof CompletionValidationError) {
        // Nothing was written. Ask for a working instant instead of reporting
        // a failure; a refusal of an instant the learner already chose is shown
        // inside the dialog so it stays open.
        if (declared) {
          setCorrectionError(e.message);
        } else {
          setCorrection({ reason: e.reason, holidayName: e.holidayName });
          setCorrectionError('');
        }
        setSubmitError(null);
        // The assignment wizard awaits this call: it must not treat a refusal
        // as a submission, so it still sees the throw while the dialog opens.
        if (options.rethrow) throw e;
        return;
      }
      const message = e instanceof Error ? e.message : 'Could not save progress';
      if (declared) setCorrectionError(message);
      else setSubmitError(message);
      if (options.rethrow) throw e;
    } finally {
      completionInFlightRef.current = false;
      setSubmitting(false);
    }
  };

  const submitDeclared = (declaredAt: string) => {
    void finalizeSubmit(lastReflectionRef.current, {
      declaredCompletedAt: declaredAt,
      manualTimeConfirmed: true,
      skipReflection: lastReflectionSkippedRef.current,
    });
  };

  return { kind, id, componentId, timerStorageKey, searchParams, navigate, canProgress, componentAccess, detail, loading: loading || preparingVideo, loadError: loadError || videoConnectionError, setLoadRevision, phase, setPhase, realDuration, setRealDuration, setPlayerPlaying, setUnsupported, setWallElapsed, expiredTiming, timingSyncError, manualTimeSeconds, setManualTimeSeconds, timeConfirmation, recordingWatchSeconds, setRecordingWatchSeconds, timeSource, setTimeSource, correction, setCorrection, correctionError, setCorrectionError, submitting, recoveringTiming, timingNotice, submitError, lectureReflectionSaved, reflectionInitialTab, setReflectionInitialTab, repeating, setRepeating, retakeOpen, setRetakeOpen, timeDecision, setTimeDecision, timeLimitIssue, setTimeLimitIssue, refreshError, rewardNotice, evidenceFiles, setPendingEvidenceFileName, confirmingEvidenceRemoval, setConfirmingEvidenceRemoval, removingEvidence, evidencePreview, setEvidencePreview, evidenceInputId, completedIds, ctx, component, recordedEvent, onContentReady, marking, verdict, meta, learnerKsbs, contentKind, isVideo, isLiveSession, liveSessionTimeLocked, canUseComponent, canRecordTime, timeLockMessage, hasActivityPanel, isAssignment, isPlainAssignment, completed, attendedLecture, recordingAttempt, nextActivity, completedTime, liveSessionRetakeLocked, noun, savedAssignment, openable, evidenceCount, usesManualTimeOnly, manualTimeMissing, criteria, finishDisabled, moduleTitle, weekTitle, weekLabel, backHref, parsed, pageTitle, activityEvidenceContext, visibleEvidenceFile, evidenceFileLabel, evidenceFileStatus, removeEvidenceFile, openEvidenceFile, elapsedSeconds, submittedTimeSeconds, plannedHours, plannedTimeLabel, restartTiming, finishConsuming, confirmCompletion, finishLectureReflection, finalizeSubmit, submitDeclared };
}

export function decodeInlineText(value: string): string {
  return value
    .replace(/&gt;/g, '>')
    .replace(/&lt;/g, '<')
    .replace(/&amp;/g, '&')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
}

export interface EvidenceContext {
  kind: LearnerKind;
  learnerId: string;
  componentId: string;
  onUploaded: (files: EvidenceRecord[]) => void;
  trainingPlanDetails: {
    moduleId: string | null; moduleTitle: string | null;
    weekId: string | null; weekTitle: string | null;
    componentId: string; componentTitle: string; componentType: string | null;
  };
}
