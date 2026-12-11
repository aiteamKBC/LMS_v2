import { useEffect, useState } from 'react';
import { ClipboardCheck, Trophy } from 'lucide-react';
import { subscribeLearnerReadInvalidation } from '@/api/learnerRead';
import type { LearnerQuizAttempt } from '@/api/learnerDetail';
import { fetchStudioQuizRequirements } from '../assessment/studioQuizRequirements';
import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import { studioStatusLabel } from '../learning/model';
import { useReferenceStudio } from './context';
import { ScoreRing } from './Art';
import { Duration, StatusPill } from './common';
import { useVisibleResource } from './useVisibleResource';
import type { Activity } from './model';

export function QuizCard({ activity: a, onOpen }: { activity: Activity; onOpen: () => void }) {
  const { identity } = useReferenceStudio();
  const kind = identity?.kind, learnerId = identity?.id;
  const { ref, visible } = useVisibleResource();
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState<{ attempt?: LearnerQuizAttempt; questions?: number | null; error?: string }>({});
  useEffect(() => subscribeLearnerReadInvalidation(() => setRevision(v => v + 1)), []);
  useEffect(() => {
    if (!kind || !learnerId || !visible || a.quizId == null || !a.canonical.contentAvailable) return;
    let active = true;
    fetchStudioQuizRequirements(kind, learnerId, a.id, String(a.quizId)).then(detail => {
      const attempts = detail.quizAttempts.filter(t => t.componentId === a.id || !t.componentId && t.quizId === a.quizId)
        .sort((x, y) => Date.parse(y.submittedAt) - Date.parse(x.submittedAt) || (y.attempt ?? 0) - (x.attempt ?? 0));
      if (active) setState({ attempt: attempts[0], questions: detail.components[0]?.quizMeta?.questions });
    }).catch(e => { if (active) setState({ error: e instanceof Error ? e.message : 'Attempt history unavailable.' }); });
    return () => { active = false; };
  }, [kind, learnerId, visible, a.id, a.quizId, a.canonical.contentAvailable, revision]);
  const last = state.attempt;
  return <article ref={ref} data-component-id={a.id} className="relative grid gap-5 overflow-hidden border-l-4 border-quiz-ink bg-quiz p-5 sm:grid-cols-[auto_minmax(0,1fr)_auto] sm:items-center sm:p-6">
    <div className="pattern-dots absolute inset-y-0 right-0 w-1/3 opacity-60 [mask-image:linear-gradient(to_left,black,transparent)]" aria-hidden="true" />
    {last ? <ScoreRing percent={last.grade * 100} passed={last.passed} size={64} /> : <span className="grid h-16 w-16 place-items-center rounded-full border-2 border-dashed border-quiz-ink/40 text-quiz-ink"><ClipboardCheck size={24} /></span>}
    <div className="relative min-w-0"><p className="text-xs font-semibold text-quiz-ink">Assessment</p><h4 className="mt-0.5 font-display text-lg leading-snug">{a.title}</h4>
      <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">{state.questions != null && <span>{state.questions} questions</span>}<Duration minutes={a.minutes} /><StudioRequiredBadge hours={a.canonical.expectedHours} /></div>
      {last && <p className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"><span className="inline-flex items-center gap-1 font-semibold"><Trophy size={16} />{last.achievedScore != null && last.totalScore != null ? `${last.achievedScore}/${last.totalScore}` : `${Math.round(last.grade * 100)}%`}</span>
        <span className={last.passed ? 'text-success' : 'text-destructive'}>{last.passed ? 'Passed' : 'Not Passed'}</span><span className="text-xs text-muted-foreground">{Math.round(last.grade * 100)}% · Attempt {last.attempt ?? 1}</span></p>}
      <div className="mt-2"><StatusPill done={a.canonical.status === 'completed'} label={studioStatusLabel(a.canonical.status)} /></div>
      {state.error && <p role="alert" className="mt-2 text-xs">{state.error} <button onClick={() => setRevision(v => v + 1)}>Retry history</button></p>}
    </div>
    {a.canonical.contentAvailable ? <button onClick={onOpen} className="relative bg-brand-deep px-5 py-2.5 text-sm font-semibold text-primary-foreground transition hover:bg-forest">{last ? 'View quiz' : 'Start quiz'}</button> : <p className="relative text-sm">Content unavailable</p>}
  </article>;
}
