import { GuidanceScreenRegistration } from '../ai/GuidanceProvider';
import { StudioLoading } from '../shared/StudioLoading';
import { StudioActivityNavigation, StudioAdjacentActivities } from '../shared/StudioActivityNavigation';
import { Check, Headphones, Play, Timer } from 'lucide-react';
import type { ReactNode } from 'react';
import type { LearnerKind } from '@/api/learnerDetail';
import { useAuth } from '@/hooks/useAuth';
import { useComponentActivityLifecycle } from '@/pages/learner/video-watch/useComponentActivityLifecycle';
import { ActivityCompletionDialogs, ActivityReflection, ComponentBody } from '@/pages/learner/video-watch/page';
import { SessionResults } from '@/components/feature/SessionResults';
import { ActivityKsbMappings } from '@/components/feature/ActivityKsbMappings';
import { formatClock, formatRecordedClock } from '@/components/feature/ReflectionWindow.helpers';
import type { StudioReadingNavigation } from '../reading/StudioReadingRoom';
import { StudioRecordingTransport } from '../reading/StudioRecordingTransport';
import type { RecordingBookmark } from '../reading/readingRoomMemory';

interface StudioMediaRoomProps {
  kind: LearnerKind;
  learnerId: string;
  componentId: string;
  title: string;
  navigation: StudioReadingNavigation;
  relatedResources?: ReactNode;
  presentation?: 'reference' | 'reading';
  playbackBookmark?: RecordingBookmark;
}

const action = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl border border-[var(--studio-border-strong)] bg-[var(--studio-content-surface)] px-4 py-3 text-sm font-bold text-[var(--studio-text)] disabled:cursor-not-allowed disabled:opacity-50';

/** Studio owns presentation only. Players, timing and completion remain canonical. */
export function StudioMediaRoom(props: StudioMediaRoomProps) {
  const { auth } = useAuth();
  const media = <MediaActivity key={`${auth.account?.id ?? 'preview'}:${props.kind}:${props.learnerId}:${props.componentId}`} {...props} />;
  return props.relatedResources ? <div className="grid min-w-0 items-start gap-6 xl:grid-cols-[minmax(0,1fr)_18rem]">
    <div className="min-w-0">{media}</div>
    <aside className="min-w-0" aria-label="Weekly resources">{props.relatedResources}</aside>
  </div> : media;
}

function MediaActivity({ kind, learnerId, componentId, title, navigation, presentation, playbackBookmark }: StudioMediaRoomProps) {
  const { auth } = useAuth();
  const account = auth.account;
  const isOwner = account?.role === 'learner' && account.subjectType === 'learner' && String(account.subjectId) === learnerId;
  const isPreview = account?.role === 'staff' || account?.role === 'admin';
  const activity = useComponentActivityLifecycle({ kind, id: learnerId, componentId, readOnly: !isOwner });
  const { component, contentKind, completed, recordingAttempt } = activity;
  const mediaKind = contentKind === 'video' || contentKind === 'audio';
  const allowed = Boolean((isOwner && activity.canProgress) || isPreview);
  const label = contentKind === 'video' ? 'Video' : component?.type?.toLowerCase() === 'podcast' ? 'Podcast' : 'Audio';
  const playable = allowed && activity.componentAccess.open && activity.openable && mediaKind;
  const missingVideo = contentKind === 'video' && !activity.parsed && !activity.recordedEvent;
  const Icon = contentKind === 'video' ? Play : Headphones;

  return <div data-reference-media={presentation ? contentKind : undefined} data-compact-media={presentation === 'reading' || undefined} data-studio-tone={contentKind === 'audio' ? 'audio' : 'learning'} className="mx-auto max-w-6xl space-y-5 text-[var(--studio-text)]">
    {presentation === 'reading' && <GuidanceScreenRegistration workflow="conversation" page="Reading Room" leave="reading-back" priority={30}
      step={activity.loading ? 'Loading recording' : completed ? 'Conversation completed' : activity.elapsedSeconds > 0 ? 'Finish listening when ready' : 'Listen to the selected recording'}
      state={activity.loading || activity.submitting ? 'loading' : !isOwner ? 'readonly' : completed ? 'complete' : !playable || activity.loadError || activity.submitError ? 'blocked' : 'available'}
      next={!activity.loading && playable && !completed && activity.phase === 'consume' ? activity.elapsedSeconds > 0 ? 'conversation-finish' : 'reading-play' : undefined}
      errors={activity.loadError || activity.submitError ? ['Review the recording or completion error on the page.'] : []}
      actions={[{target:'reading-back',label:'Back to Week',instruction:'Use Back to Week when ready to leave this activity. Close any completion form using its own controls first.'},{target:'reading-play',label:'Play recording',instruction:'Start the assigned recording yourself and listen. You decide when to finish.'},
        {target:'conversation-finish',label:'Finish listening',instruction:'When you have finished listening, select Finish listening yourself and follow the existing completion choice.',enabled:!activity.finishDisabled && !activity.submitting}]} />}
    <StudioActivityNavigation navigation={navigation} />
    <section aria-labelledby="studio-media-title" className="overflow-hidden rounded-3xl border border-[var(--studio-border)] bg-[var(--studio-surface)] shadow-sm">
      <header className="flex flex-wrap items-center gap-4 border-b border-[var(--studio-border)] p-5 sm:p-7">
        <span className="grid h-12 w-12 shrink-0 place-items-center rounded-2xl bg-[var(--studio-content-surface)]"><Icon size={24} aria-hidden="true" /></span>
        <div className="min-w-0 flex-1">
          <p className="mb-1 text-xs font-bold uppercase tracking-widest text-[var(--studio-text-muted)]">{label}</p>
          <h1 id="studio-media-title" className="break-words text-2xl font-bold leading-tight sm:text-3xl">{title}</h1>
        </div>
        {completed && <span className="inline-flex items-center gap-1 rounded-full bg-[var(--studio-sage-surface)] px-3 py-2 text-xs font-bold text-[var(--studio-sage-ink)]"><Check size={16} aria-hidden="true" />Completed</span>}
      </header>
      <div className="space-y-5 p-4 sm:p-7">
        {presentation === 'reading' && completed && <p role="status" className="text-sm font-semibold text-[var(--studio-sage-ink)]">Completed</p>}
        {activity.loading ? <StudioLoading label="Loading your media…" />
          : activity.loadError ? <div role="alert"><p>{activity.loadError}</p><button className={action} onClick={() => activity.setLoadRevision(value => value + 1)}>Try again</button></div>
          : !component || !mediaKind ? <p>This media activity is not available in your plan.</p>
          : !allowed ? <p role="alert">You cannot access this learner's media activity.</p>
          : !activity.componentAccess.open ? <p role="status">This activity is not currently available.</p>
          : !activity.openable ? <p role="status">This media is not currently available to open.</p>
          : missingVideo ? <p role="status">This video has no playable URL yet.</p>
          : activity.phase === 'reflect' ? <ActivityReflection activity={activity} />
          : <div className="min-w-0 [&>div]:max-w-full [&>div]:border-[var(--studio-border)] [&>div]:bg-none [&_.bg-violet-100]:bg-[var(--studio-content-surface)] [&_.text-violet-600]:text-[var(--studio-content-ink)] [&_a]:text-[var(--studio-content-ink)] [&_audio]:max-w-full [&_iframe]:max-w-full">
            {activity.recordedEvent && component.recordingSeriesId && component.recordingSessionNumber
              ? <SessionResults seriesId={component.recordingSeriesId} sessionNumber={component.recordingSessionNumber}
                recordingDate={component.recordingDate} recordingsOnly learner={{ kind, id: learnerId }}
                preview={!isOwner} onRecordingPlayingChange={activity.setPlayerPlaying} />
              : <ComponentBody component={component} contentKind={contentKind} parsed={activity.parsed} title={title}
                readingCompanion={contentKind === 'audio'}
                renderAudio={(player, ref) => <StudioRecordingTransport audioRef={ref} title={title} presentation={presentation} bookmark={playbackBookmark}>{player}</StudioRecordingTransport>}
                preview={!isOwner} onDuration={duration => activity.setRealDuration(previous => previous ?? duration)}
                onProgress={() => undefined} onPlayingChange={activity.setPlayerPlaying}
                onContentReady={activity.onContentReady} onEnded={() => activity.setPlayerPlaying(false)}
                onUnsupported={() => activity.setUnsupported(true)} />}
          </div>}

        {playable && !missingVideo && <>
          {!isOwner ? <p role="status" className="rounded-xl bg-[var(--studio-canvas)] p-4 text-sm">Preview only. Playback does not record learner progress or learning hours.</p>
            : <div className={`flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-canvas)] p-4 ${presentation === 'reading' ? 'studio-listening-time' : ''}`}>
              <div className="flex items-center gap-3"><Timer size={20} aria-hidden="true" /><div>
                <p className="text-xs text-[var(--studio-text-muted)]">{completed && !recordingAttempt ? 'Recorded time' : 'Activity time'}</p>
                <strong className="font-mono text-lg tabular-nums" aria-label="Activity time">{completed && !recordingAttempt ? formatRecordedClock(activity.completedTime) ?? 'Not recorded' : formatClock(activity.elapsedSeconds)}</strong>
              </div></div>
              {activity.plannedTimeLabel && <p className="text-sm text-[var(--studio-text-muted)]">Planned time: {activity.plannedTimeLabel}</p>}
              {recordingAttempt ? <>
                {contentKind === 'video' && <button type="button" className={action}
                  disabled={activity.finishDisabled || activity.loading || activity.submitting || activity.phase !== 'consume'}
                  onClick={() => { activity.setTimeSource('input'); activity.setPhase('time-entry'); }}>Add manual time</button>}
                <button data-studio-guide={presentation === "reading" ? "conversation-finish" : undefined} className={action} disabled={activity.finishDisabled || activity.loading || activity.submitting || activity.phase !== 'consume'} onClick={activity.finishConsuming}>Finish {contentKind === 'video' ? 'video' : 'listening'}<Check size={16} aria-hidden="true" /></button>
              </>
                : <button className={action} onClick={() => activity.setRetakeOpen(true)}>Record another attempt</button>}
            </div>}
          <ActivityKsbMappings mappings={component?.ksbMappings} learnerKsbs={activity.learnerKsbs} />
        </>}
        {activity.expiredTiming && isOwner && <div role="alert"><p>Your time needs to sync before you finish. Your draft is kept.</p><button className={action} disabled={activity.recoveringTiming} onClick={activity.restartTiming}>{activity.recoveringTiming ? 'Restoring…' : 'Restore saved time'}</button></div>}
        {[activity.submitError, activity.timingSyncError, activity.refreshError].filter(Boolean).map((error, index) => <p key={index} role="alert" className="text-sm text-[var(--studio-danger)]">{error}</p>)}
        {[activity.timingNotice, activity.rewardNotice].filter(Boolean).map((notice, index) => <p key={index} role="status" className="text-sm text-[var(--studio-text-muted)]">{notice}</p>)}
      </div>
    </section>
    <ActivityCompletionDialogs activity={activity} />
    <StudioAdjacentActivities navigation={navigation} />
  </div>;
}
