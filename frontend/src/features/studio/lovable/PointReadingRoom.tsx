import { StudioLoading } from '../shared/StudioLoading';
import { lazy, Suspense, useRef, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import type { CanonicalWeek } from '@/api/weeklyLearning';
import { useAuth } from '@/hooks/useAuth';
import { studioActivityHref, studioWeekHref } from '../learning/model';
import type { ReadingRoomDraft, RecordingBookmark } from '../reading/readingRoomMemory';
import { useReferenceStudio } from './context';
import { isReadingRoomAudio, type Activity } from './model';
import { tutorConversationMapping } from './tutorConversationMapping';
import { isStudioNavigationOnly } from '../week/presentation';

const Reading = lazy(() => import('../reading/StudioReadingRoom').then(m => ({ default: m.StudioReadingRoom })));
const Media = lazy(() => import('../media/StudioMediaRoom').then(m => ({ default: m.StudioMediaRoom })));

/** One canonical media engine in the existing Tutor conversation panel. */
export function PointReadingRoom({ activity, activities, week, onClose, onOpen }: {
  activity: Activity; activities: Activity[]; week: CanonicalWeek; onClose: () => void; onOpen: (activity: Activity) => void;
}) {
  const { identity } = useReferenceStudio();
  const { auth } = useAuth();
  const [openedRecording, setOpenedRecording] = useState<string | null>(null);
  const scope = `${auth.account?.id ?? 'preview'}:${identity?.kind}:${identity?.id}:${week.moduleId}:${week.id}`;
  const memory = useRef({ scope, drafts: new Map<string, ReadingRoomDraft>(), playback: new Map<string, RecordingBookmark>(), conversationOpen: false });
  if (memory.current.scope !== scope) memory.current = { scope, drafts: new Map(), playback: new Map(), conversationOpen: false };
  const session = memory.current;
  const readings = activities.filter(a => a.type === 'reading' && !isStudioNavigationOnly(a.canonical));
  const directAudio = isReadingRoomAudio(activity) ? activity : null;
  const directReadings = directAudio ? readings.filter(a => directAudio.canonical.sourceReadingComponentIds?.includes(a.id)) : [];
  const pointDestinations = directAudio && !directAudio.canonical.sourceReadingComponentIds?.length && directAudio.canonical.contentAvailable === true
    ? readings.filter(a => a.canonical.contentAvailable === true && directAudio.canonical.additionalPointReadingRoomIds?.includes(a.id)) : [];
  const roomReadings = directReadings.length ? directReadings : pointDestinations;
  const reading = activity.type === 'reading' ? activity : roomReadings.length === 1 ? roomReadings[0] : undefined;
  if (!identity || isStudioNavigationOnly(activity.canonical)) return null;
  const draftFor = (id: string) => { if (!session.drafts.has(id)) session.drafts.set(id, {}); return session.drafts.get(id)!; };
  if (directAudio) {
    session.conversationOpen = true;
    roomReadings.forEach(r => { draftFor(r.id).conversationId = directAudio.id; });
  }
  const navigation = (a: Activity) => ({ embedded: true, navigationProvidedByParent: true,
    weekHref: studioWeekHref(week), pointHref: studioWeekHref(week), pointLabel: week.title, eyebrow: '',
    completionHref: studioActivityHref(identity.kind, identity.id, a.canonical, week.title) });
  const { linked, additional, unresolved } = tutorConversationMapping(activities, reading?.id ?? '');
  const recordings = [...linked, ...additional];
  const resources = <nav aria-label="Learning Point readings" className="studio-week-readings"><p className="text-xs font-bold uppercase tracking-[0.14em] text-muted-foreground">Learning Point readings</p>
    <ul className="mt-3 space-y-1">{readings.map(a => <li key={a.id}><button className={`w-full rounded-lg px-2 py-1.5 text-left text-sm ${reading?.id === a.id ? 'bg-reading font-semibold' : 'hover:bg-secondary'}`}
      aria-current={a.id === reading?.id ? 'page' : undefined} onClick={() => onOpen(a)}>{a.title}</button></li>)}</ul>
  </nav>;
  const mappingNotice = !!unresolved.length && <details className="mt-3 text-sm"><summary>Unmatched assigned conversations ({unresolved.length})</summary>
    <p>These assigned recordings need a verified reading link. They cannot be used as another reading’s conversation.</p><ul>{unresolved.map(a => <li key={a.id}><button className="underline" disabled={!a.canonical.contentAvailable} onClick={() => onOpen(a)}>{a.title}</button></li>)}</ul>
  </details>;
  const draft = reading ? draftFor(reading.id) : undefined;
  return <div className="studio-reference-reading"><Suspense fallback={<StudioLoading label="Loading Reading Room…" />}>
    {reading ? <Reading kind={identity.kind} learnerId={identity.id} componentId={reading.id} title={reading.title} navigation={navigation(reading)}
      presentation="reference" onBack={onClose} resourceNavigation={resources} draftMemory={draft}
      companions={recordings.map(a => ({ id: a.id, title: a.title, expectedHours: a.canonical.expectedHours, available: a.canonical.contentAvailable,
        category: additional.some(item => item.id === a.id) ? 'point' : 'reading' }))}
      tutorConversation={{ initialId: draft?.conversationId, initialOpen: session.conversationOpen, mappingNotice,
        onSelection: id => { if (draft) draft.conversationId = id; }, onModeChange: open => { session.conversationOpen = open; },
        render: companion => {
          const audio = recordings.find(a => a.id === companion.id);
          if (!audio) return <p role="status">No verified tutor conversation is available for this reading.</p>;
          if (!session.playback.has(audio.id)) session.playback.set(audio.id, {});
          return <section aria-label={`Tutor conversation: ${audio.title}`} className="studio-compact-listening" data-audio-component-id={audio.id}>
            <Suspense fallback={<StudioLoading compact label="Loading conversation…" />}><Media key={audio.id} kind={identity.kind} learnerId={identity.id} componentId={audio.id} title={audio.title}
              navigation={navigation(audio)} presentation="reading" playbackBookmark={session.playback.get(audio.id)} /></Suspense>
          </section>;
        } }} />
      : <div className="p-6"><button onClick={onClose} className="inline-flex items-center gap-2 text-sm font-semibold"><ArrowLeft size={16} />Back to Week</button><h1 className="my-4 font-display text-xl">Reading Room</h1>
        <p role="status">{directReadings.length > 1 ? 'This conversation explicitly references multiple readings. Select its reading to continue.' : 'This assigned conversation has no verified reading link in this Point. A curriculum mapping review is needed.'}</p>
        <p className="my-3">{activity.title}</p>{resources}{mappingNotice}
        {directAudio && directReadings.length === 0 && (directAudio.canonical.contentAvailable && openedRecording === `${scope}:${directAudio.id}`
          ? <Media key={directAudio.id} kind={identity.kind} learnerId={identity.id} componentId={directAudio.id} title={directAudio.title} navigation={navigation(directAudio)} presentation="reading" />
          : <button className="mt-4 underline" disabled={!directAudio.canonical.contentAvailable} onClick={() => setOpenedRecording(`${scope}:${directAudio.id}`)}>{directAudio.canonical.contentAvailable ? 'Open assigned recording' : 'Content unavailable'}</button>)}
      </div>}
  </Suspense></div>;
}
