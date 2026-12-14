import { StudioLoading } from '../shared/StudioLoading';
import { useAuth } from '@/hooks/useAuth';
import type { LearnerKind } from '@/api/learnerDetail';
import { useComponentActivityLifecycle } from '@/pages/learner/video-watch/useComponentActivityLifecycle';
import { ActivityCompletionDialogs, ActivityReflection, ComponentBody } from '@/pages/learner/video-watch/page';
import { SavedReflection } from '@/components/feature/SavedReflection';
import { ActivityKsbMappings } from '@/components/feature/ActivityKsbMappings';
import { formatClock, formatRecordedClock } from '@/components/feature/ReflectionWindow.helpers';
import type { StudioReadingNavigation } from '../reading/StudioReadingRoom';
import { assessmentAction, StudioAssessmentFrame } from './StudioAssessmentFrame';

interface Props { kind: LearnerKind; learnerId: string; componentId: string; title: string; navigation: StudioReadingNavigation }
export function StudioReflectionRoom(props: Props) {
  const { auth } = useAuth();
  return <ReflectionActivity key={`${auth.account?.id}:${props.kind}:${props.learnerId}:${props.componentId}`} {...props} />;
}
function ReflectionActivity({ kind, learnerId, componentId, title, navigation }: Props) {
  const { auth } = useAuth();
  const account = auth.account;
  const owner = account?.role === 'learner' && account.subjectType === 'learner' && String(account.subjectId) === learnerId;
  const preview = account?.role === 'staff' || account?.role === 'admin';
  const activity = useComponentActivityLifecycle({ kind, id: learnerId, componentId, readOnly: !owner });
  const { component, completed } = activity;
  const allowed = ((owner && activity.canProgress) || preview) && activity.componentAccess.open && activity.openable;
  return <StudioAssessmentFrame title={title} type="Reflection" navigation={navigation}>
    {activity.loading ? <StudioLoading label="Loading your reflection…" />
      : activity.loadError ? <div role="alert"><p>{activity.loadError}</p><button className={assessmentAction} onClick={() => activity.setLoadRevision(value => value + 1)}>Try again</button></div>
      : !component || activity.contentKind !== 'reflection' || !allowed ? <p role="alert">This assigned reflection is not available.</p>
      : <div className="space-y-5">
        {activity.phase === 'reflect' && owner ? <ActivityReflection activity={activity} /> : <>
          <ComponentBody component={component} contentKind="reflection" parsed={activity.parsed} title={title} preview={!owner}
            onDuration={duration => activity.setRealDuration(previous => previous ?? duration)} onProgress={() => undefined}
            onPlayingChange={activity.setPlayerPlaying} onEnded={() => activity.setPlayerPlaying(false)} onUnsupported={() => activity.setUnsupported(true)} />
          <ActivityKsbMappings mappings={component.ksbMappings} learnerKsbs={activity.learnerKsbs} />
          {!owner ? <p role="status">Preview only. Reflections and learning hours cannot be recorded.</p> : <>
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-canvas)] p-4">
              <p>{completed && !activity.recordingAttempt ? 'Recorded time' : 'Activity time'}: <strong aria-label="Activity time" className="font-mono">{completed && !activity.recordingAttempt ? formatRecordedClock(activity.completedTime) ?? 'Not recorded' : formatClock(activity.elapsedSeconds)}</strong></p>
              {activity.recordingAttempt ? <button className={assessmentAction} disabled={activity.finishDisabled || activity.submitting} onClick={activity.finishConsuming}>Continue to reflection</button>
                : <button className={assessmentAction} onClick={() => activity.setRetakeOpen(true)}>Record another attempt</button>}
            </div>
            {completed && <p role="status" className="rounded-xl bg-[var(--studio-sage-surface)] p-4 text-[var(--studio-sage-ink)]">Reflection recorded</p>}
            {activity.verdict && <div role="status"><strong>{activity.verdict.label}</strong><p>{activity.verdict.detail}</p>{activity.marking?.feedback && <p>Coach feedback: {activity.marking.feedback}</p>}</div>}
            {(completed || activity.verdict) && <SavedReflection learnerKind={kind} learnerId={learnerId} activityType={activity.noun} activityId={componentId} />}
          </>}
        </>}
        {activity.expiredTiming && owner && <div role="alert"><p>Your time needs to sync before you finish. Your draft is kept.</p><button className={assessmentAction} disabled={activity.recoveringTiming} onClick={activity.restartTiming}>Restore saved time</button></div>}
        {[activity.submitError, activity.timingSyncError, activity.refreshError].filter(Boolean).map((error, index) => <p key={index} role="alert">{error}</p>)}
        {activity.timingNotice && <p role="status">{activity.timingNotice}</p>}
      </div>}
    <ActivityCompletionDialogs activity={activity} />
  </StudioAssessmentFrame>;
}
