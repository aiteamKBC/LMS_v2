import { useCallback, useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { useMyLearningModule } from '@/api/myLearning';
import { loadLearningReflectionStatuses, learningReflectionStatusKey } from '@/api/reflectionSubmission';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { buildUnifiedLearningSummary } from '@/pages/learner/my-learning/learningSummary';
import type { SubjectEntry } from '@/pages/learner/my-learning/learningSummary';
import { componentNoun, gradePercent } from '@/utils/learnerJourney';
import { SavedReflection } from '@/components/feature/SavedReflection';
import { useStudioIdentity, type StudioLearnerIdentity } from '../learning/useStudioLearning';
import { studioBasePath } from '../learning/model';
import { StudioLearningEmpty } from '../learning/StudioLearning';
import { StudioPageHeader } from '../shared/StudioPageHeader';
import { ReadState, studioCard } from '../progress/StudioProgress';
import { StudioCertificates } from './StudioCertificates';
import { ReviewRecordedActivity } from './ReviewRecordedActivity';

import { useWeeklyLearning } from '@/hooks/useWeeklyLearning';
import { studentWeekId, type CanonicalWeek } from '@/api/weeklyLearning';
import { selectedNavigation } from '@/api/weeklyLearningContract';
import { studioHomeResource, studioWeekResource } from '../home/studioHomeRead';
import { WeeklyRecordSummary, WeeklyRecordKsbs, WeeklyRecordHours } from './WeeklyRecordProgress';
import { useStudioModuleId } from '@/features/learning-view/StudioEligibilityContext';

const noCachedStatuses = () => undefined;
function reflectionIdentity(entry: SubjectEntry) {
  const component = entry.native;
  if (!component) return null;
  if (component.isQuiz && component.quizMeta) return { type: 'quiz', id: `quiz-${component.quizMeta.quizId}` };
  return component.componentId ? { type: componentNoun(component.type), id: component.componentId } : null;
}

export default function StudioLearningRecordPage() {
  const identity = useStudioIdentity();
  const { auth } = useAuth();
  if (!identity) return <StudioLearningEmpty title="A verified learner is required" />;
  return <LearningRecord key={`${auth.account?.id}:${auth.account?.role}:${identity.kind}:${identity.id}`} identity={identity} preview={auth.account?.role !== 'learner'} />;
}

function LearningRecord({ identity, preview }: { identity: StudioLearnerIdentity; preview: boolean }) {
  const currentModuleId = useStudioModuleId();
  const [params, setParams] = useSearchParams();
  const view = params.get('view') ?? 'activities';
  const requestedWeek = params.get('week');
  const requestedModule = params.get('module');
  const resource = useMemo(() => requestedWeek ? studioWeekResource(requestedWeek) : studioHomeResource, [requestedWeek]);
  const permitted = !!currentModuleId && (!requestedModule || requestedModule === currentModuleId);
  const weekly = useWeeklyLearning(identity.kind, identity.id, permitted, requestedModule ?? currentModuleId, permitted, true, !requestedWeek, resource);
  const plan = weekly.real;
  const selected = plan?.selectedWeek;
  const week = plan ? selectedNavigation(plan) : undefined;
  const changeSelection = (values: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    // Pin the resolved week before switching tabs, even on an initial URL.
    if (week) { next.set('module', week.moduleId); next.set('week', studentWeekId(week)); }
    for (const [key, value] of Object.entries(values)) {
      if (value == null) next.delete(key); else next.set(key, value);
    }
    setParams(next);
  };
  if (!permitted) return <section role="alert" className={studioCard}>
    <p>This module is unavailable in your current Studio view.</p>
    <Link className="underline" to={`${studioBasePath()}/learning-record`}>Open your current learning record</Link>
  </section>;
  return <div className="space-y-5">
    <StudioPageHeader eyebrow="Your learning journey" title="Learning Record" description="Your learning, evidence and certificates by week." compact />
    {preview && <p className="rounded-xl bg-[var(--studio-accent-surface)] p-4 text-sm">Read-only learner preview</p>}
    <ReadState loading={weekly.loading} error={weekly.loadError ?? ''} retry={weekly.refresh}>
      {plan?.modules.length ? <section className={`${studioCard} grid gap-4 sm:grid-cols-2`} aria-label="Learning Record selection">
        <div><label className="block text-sm font-semibold" htmlFor="record-module">Course or module</label>
          <select id="record-module" className="mt-2 w-full rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-3" value={week?.moduleId ?? requestedModule ?? ''} onChange={event => changeSelection({ module: event.target.value, week: null })}>
            {!week && !requestedModule && <option value="">Select a module</option>}
            {plan.modules.map(module => <option key={module.id} value={module.id}>{module.title}</option>)}
          </select></div>
        <div><label className="block text-sm font-semibold" htmlFor="record-week">Week</label>
          <select id="record-week" className="mt-2 w-full rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-3" value={week ? studentWeekId(week) : ''} onChange={event => changeSelection({ week: event.target.value })} disabled={!week}>
            {!week && <option value="">No weeks available</option>}
            {plan.weeks.filter(item => item.moduleId === (week?.moduleId ?? requestedModule)).map(item => <option key={item.id} value={studentWeekId(item)}>Week {item.weekNumber} &middot; {item.title}</option>)}
          </select></div>
      </section> : <p className={studioCard}>No learning records are available yet.</p>}
      {selected && week && <>
        <WeeklyRecordSummary week={selected} />
        <nav className="flex flex-wrap gap-2" aria-label="Learning Record sections">
          {[['activities', 'Learning achievements'], ['ksb', 'KSB evidence'], ['hours', 'Accepted hours'], ['certificates', 'Certificates']].map(([key, label]) => <button type="button" key={key} aria-current={view === key ? 'page' : undefined} className={`rounded-xl border border-[var(--studio-border)] px-4 py-3 text-sm font-semibold ${view === key ? 'bg-[var(--studio-accent-surface)]' : 'bg-[var(--studio-surface)]'}`} onClick={() => changeSelection({ view: key })}>{label}</button>)}
        </nav>
        {view === 'ksb' ? <WeeklyRecordKsbs week={selected} /> : view === 'hours' ? <WeeklyRecordHours week={selected} /> : view === 'certificates' ?
          week.weekId ? <StudioCertificates key={`${week.moduleId}:${week.weekId}`} identity={identity} preview={preview} subjects={[]} weekRef={`week:${week.moduleId}:${week.weekId}`} /> : <p className={studioCard}>No lesson Points are assigned to this week.</p>
          : <section className={studioCard} aria-label="Recorded learning">
            <h2 className="text-xl font-semibold">Learning achievements</h2>
            <p className="mt-2 text-sm text-[var(--studio-text-muted)]">Completed activities and recorded quiz results for the selected week.</p>
            <p className="mt-3 text-sm">{selected.activities.filter(activity => activity.status === 'completed').length} of {selected.activities.length} activities complete</p>
            <ModuleRecord key={`${week.moduleId}:${week.weekId}`} identity={identity} week={week} preview={preview} />
          </section>}
      </>}
    </ReadState>
    <Link className="inline-block text-sm font-semibold underline underline-offset-4" to={studioBasePath()}>Explore modules and week completion</Link>
  </div>;
}

function ModuleRecord({ identity, week, preview }: { identity: StudioLearnerIdentity; week: CanonicalWeek; preview: boolean }) {
  const moduleRef = `current:${week.moduleId}`;
  const module = useMyLearningModule(identity.kind, identity.id, moduleRef);
  const readStatuses = useCallback((_kind: string, _id: string, signal?: AbortSignal, revalidate?: boolean) => loadLearningReflectionStatuses({ learnerKind: identity.kind, learnerId: identity.id }, { signal, revalidate }), [identity.kind, identity.id]);
  const reflections = useLiveLearnerRead(identity.kind, identity.id, true, readStatuses, noCachedStatuses);
  const subjects = module.data ? buildUnifiedLearningSummary(module.data.activity, module.data.detail, module.data.metadata).subjects : [];
  const entries = subjects.find(subject => subject.id === module.data?.subjectId)?.activities ?? [];
  const reflectionStatus = (entry: SubjectEntry) => {
    const target = reflectionIdentity(entry);
    return !reflections.error && target ? reflections.data?.[learningReflectionStatusKey(target.type, target.id)] : undefined;
  };
  const recorded = entries.filter(entry => !!week.weekId && entry.native?.weekId === week.weekId
    && (entry.completed || entry.bestScorePercent != null || entry.native?.quizAttempts?.length || reflectionStatus(entry)));
  return <div className="mt-5"><ReadState loading={module.loading} error={module.error} retry={module.refresh}>
    {reflections.error && <p role="alert">Reflection statuses could not load. <button type="button" className="underline" onClick={reflections.refresh}>Retry reflections</button></p>}
    {recorded.length ? <ul className="divide-y divide-[var(--studio-border)]">{recorded.map(entry => {
      const reflection = reflectionStatus(entry);
      const target = reflectionIdentity(entry);
      return <li key={entry.id} className="flex flex-wrap items-start justify-between gap-4 py-5">
        <div className="min-w-0 flex-1"><p className="text-sm text-[var(--studio-text-muted)]">{entry.week || entry.category}</p><h3 className="mt-1 break-words font-semibold">{entry.title}</h3>
          <p className="mt-2 text-sm">{entry.completed ? 'Completed activity' : 'Recorded activity'}{entry.bestScorePercent != null ? ` · Best quiz result: ${entry.bestScorePercent}%` : ''}</p>
          {reflection && <p className="mt-1 text-sm">Reflection: {reflection.replaceAll('_', ' ')}</p>}
          {entry.native?.quizAttempts?.map((attempt, index) => <p key={`${attempt.attempt}:${attempt.submittedAt}:${index}`} className="mt-1 text-sm text-[var(--studio-text-muted)]">{attempt.attempt != null ? `Attempt ${attempt.attempt}` : 'Quiz result'}: {gradePercent(attempt.grade)}% · {attempt.passed ? 'Passed' : 'Not passed'}</p>)}
          {reflection && target && <SavedReflection learnerKind={identity.kind} learnerId={identity.id} activityType={target.type} activityId={target.id} />}
        </div>
        <ReviewRecordedActivity entry={entry} identity={identity} preview={preview} />
      </li>;
    })}</ul> : <p className="py-5 text-sm">No completed activities or results have been recorded for this week.</p>}
  </ReadState></div>;
}
