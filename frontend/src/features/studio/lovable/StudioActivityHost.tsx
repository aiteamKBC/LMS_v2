import { StudioLoading } from '../shared/StudioLoading';
import { lazy, Suspense, useState } from 'react';
import { X } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { CanonicalWeek } from '@/api/weeklyLearning';
import { studioActivityHref, studioWeekHref } from '../learning/model';
import { useReferenceStudio } from './context';
import { StudioDialog } from './StudioDialog';
import { isReadingRoomAudio, type Activity } from './model';
import { PointReadingRoom } from './PointReadingRoom';
import { isStudioNavigationOnly } from '../week/presentation';
import { useAuth } from '@/hooks/useAuth';

const Media = lazy(() => import('../media/StudioMediaRoom').then(m => ({ default: m.StudioMediaRoom })));
const Quiz = lazy(() => import('../assessment/StudioQuizRoom').then(m => ({ default: m.StudioQuizRoom })));
const Reflection = lazy(() => import('../assessment/StudioReflectionRoom').then(m => ({ default: m.StudioReflectionRoom })));
const Slides = lazy(() => import('@/pages/learner/video-watch/page'));

export function StudioActivityHost({ activity, week, onClose, roomActivities, onOpen, inline = false }: {
  activity: Activity; week: CanonicalWeek; onClose: () => void; readings: Activity[]; onOpen: (a: Activity) => void;
  inline?: boolean;
  roomActivities?: Activity[];
}) {
  const { identity } = useReferenceStudio();
  const { auth } = useAuth();
  const [busyQuiz, setBusyQuiz] = useState(false);
  const [confirmExit, setConfirmExit] = useState(false);
  if (!identity || isStudioNavigationOnly(activity.canonical)) return null;
  const slides = activity.canonical.type.trim().toLowerCase() === 'powerpoint';
  const liveSession = activity.canonical.type.trim().toLowerCase().replace(/-/g, '_') === 'live_session';
  const owner = auth.account?.role === 'learner' && auth.account.subjectType === 'learner'
    && String(auth.account.subjectId) === identity.id && auth.account.learnerType === identity.kind;
  if (activity.type === 'reading' || isReadingRoomAudio(activity)) {
    return <PointReadingRoom activity={activity} activities={roomActivities ?? [activity]} week={week} onClose={onClose} onOpen={onOpen} />;
  }
  const href = studioActivityHref(identity.kind, identity.id, activity.canonical, week.title);
  const navigation = { embedded: true, navigationProvidedByParent: true,
    weekHref: studioWeekHref(week), pointHref: studioWeekHref(week), pointLabel: week.title, eyebrow: '', completionHref: href };
  const props = { kind: identity.kind, learnerId: identity.id, componentId: activity.id, title: activity.title, navigation };
  const close = () => { if (busyQuiz) setConfirmExit(true); else onClose(); };
  const body = !activity.canonical.contentAvailable ? <p role="alert" className="p-6">This assigned resource is unavailable.</p>
    : activity.type === 'quiz' ? <Quiz {...props} presentation="reference" quizId={activity.quizId} onBack={onClose} onPhaseChange={phase => setBusyQuiz(phase === 'quiz' || phase === 'reflect')} />
    : activity.type === 'reflection' ? <Reflection {...props} />
    : activity.type === 'video' || activity.type === 'podcast' || activity.type === 'narrated' ? <Media {...props} presentation="reference" />
    : slides || liveSession ? <Slides studio={{ ...identity, componentId: activity.id, readOnly: !owner, backHref: studioWeekHref(week), ...(slides ? { presentationOnly: true } : {}) }} />
    : <div className="p-6"><h2 className="font-display text-2xl">{activity.title}</h2><p className="mt-4">Open this assigned activity using its existing learner workflow.</p>{href && <Link to={href} target="_blank" rel="noopener noreferrer" className="mt-5 inline-flex bg-primary px-4 py-2 text-primary-foreground">Open activity</Link>}</div>;
  if (inline) return <div className="studio-inline-audio"><Suspense fallback={<StudioLoading compact label="Loading recording…" />}>{body}</Suspense><button onClick={onClose} className="mt-3 text-xs underline">Close player</button></div>;
  return <StudioDialog title={activity.title} onClose={close} wide={slides || liveSession}>
    <div className={`studio-reference-engine studio-reference-${activity.type}`}><Suspense fallback={<StudioLoading label="Loading assigned activity…" />}>{body}</Suspense></div>
    {confirmExit && <section role="alertdialog" aria-modal="true" aria-label="Leave this quiz?" className="studio-exit-confirm" onKeyDown={event => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); }
      if (event.key === 'Tab') { const buttons = [...event.currentTarget.querySelectorAll('button')];
        if (event.shiftKey && document.activeElement === buttons[0]) { event.preventDefault(); buttons.at(-1)?.focus(); }
        else if (!event.shiftKey && document.activeElement === buttons.at(-1)) { event.preventDefault(); buttons[0]?.focus(); } }
    }}>
      <button type="button" aria-label="Close leave quiz confirmation" className="float-right rounded-lg p-2" onClick={() => setConfirmExit(false)}><X size={20} /></button>
      <h3 className="font-display text-xl">Leave this quiz?</h3><p className="mt-3 text-sm">Answers in this open attempt will not be submitted. Existing saved attempts are kept.</p>
      <div className="mt-5 flex gap-3"><button autoFocus className="bg-primary px-4 py-2 text-primary-foreground" onClick={() => setConfirmExit(false)}>Keep working</button><button className="border px-4 py-2" onClick={onClose}>Leave quiz</button></div>
    </section>}
  </StudioDialog>;
}
