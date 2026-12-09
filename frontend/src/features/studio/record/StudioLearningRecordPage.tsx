import { useCallback, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { useMyLearningCatalogue, useMyLearningModule } from '@/api/myLearning';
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
import { ReadState, studioCard, StudioProgressSummary, StudioKsbProgress, StudioHoursProgress } from '../progress/StudioProgress';
import { StudioCertificates } from './StudioCertificates';
import { ReviewRecordedActivity } from './ReviewRecordedActivity';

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
  const catalogue = useMyLearningCatalogue(identity.kind, identity.id);
  const [params, setParams] = useSearchParams();
  const view = params.get('view') ?? 'activities';
  const [selected, setSelected] = useState('');
  const modules = catalogue.data?.modules ?? [];
  const moduleRef = modules.some(module => module.id === selected) ? selected : modules[0]?.id;
  return <div className="space-y-5">
    <StudioPageHeader eyebrow="Your learning journey" title="Learning Record" description={catalogue.data?.learner.programme || 'Your learning, evidence and certificates.'} compact />
    {preview && <p className="rounded-xl bg-[var(--studio-accent-surface)] p-4 text-sm">Read-only learner preview</p>}
    <StudioProgressSummary identity={identity} />
    <nav className="flex flex-wrap gap-2" aria-label="Learning Record sections">
      {[['activities', 'Learning achievements'], ['ksb', 'KSB evidence'], ['hours', 'Accepted hours'], ['certificates', 'Certificates']].map(([key, label]) => <button type="button" key={key} aria-current={view === key ? 'page' : undefined} className={`rounded-xl border border-[var(--studio-border)] px-4 py-3 text-sm font-semibold ${view === key ? 'bg-[var(--studio-accent-surface)]' : 'bg-[var(--studio-surface)]'}`} onClick={() => setParams({ view: key })}>{label}</button>)}
    </nav>
    {view === 'ksb' ? <StudioKsbProgress identity={identity} /> : view === 'hours' ? <StudioHoursProgress identity={identity} /> : <ReadState loading={catalogue.loading} error={catalogue.error} retry={catalogue.refresh}>
      {view === 'certificates' ? <StudioCertificates identity={identity} preview={preview} subjects={modules.map(module => ({ ...module, activities: [] }))} /> : <section className={studioCard} aria-label="Recorded learning">
        <h2 className="text-xl font-semibold">Learning achievements</h2>
        <p className="mt-2 text-sm text-[var(--studio-text-muted)]">Completed activities and recorded quiz results. Accepted evidence and issued certificates are shown separately.</p>
        {modules.length ? <>
          <label className="mt-5 block text-sm font-semibold" htmlFor="record-module">Course or module</label>
          <select id="record-module" className="mt-2 w-full rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-3" value={moduleRef} onChange={event => setSelected(event.target.value)}>{modules.map(module => <option key={module.id} value={module.id}>{module.title}</option>)}</select>
          <p className="mt-3 text-sm">{modules.find(module => module.id === moduleRef)?.completedActivityCount} of {modules.find(module => module.id === moduleRef)?.activityCount} activities complete</p>
          <ModuleRecord key={moduleRef} identity={identity} moduleRef={moduleRef} preview={preview} />
        </> : <p className="mt-5">No learning records are available yet.</p>}
      </section>}
    </ReadState>}
    <Link className="inline-block text-sm font-semibold underline underline-offset-4" to={studioBasePath()}>Explore modules and week completion</Link>
  </div>;
}

function ModuleRecord({ identity, moduleRef, preview }: { identity: StudioLearnerIdentity; moduleRef?: string; preview: boolean }) {
  const module = useMyLearningModule(identity.kind, identity.id, moduleRef);
  const readStatuses = useCallback((_kind: string, _id: string, signal?: AbortSignal, revalidate?: boolean) => loadLearningReflectionStatuses({ learnerKind: identity.kind, learnerId: identity.id }, { signal, revalidate }), [identity.kind, identity.id]);
  const reflections = useLiveLearnerRead(identity.kind, identity.id, true, readStatuses, noCachedStatuses);
  const subjects = module.data ? buildUnifiedLearningSummary(module.data.activity, module.data.detail, module.data.metadata).subjects : [];
  const entries = subjects.find(subject => subject.id === module.data?.subjectId)?.activities ?? [];
  const reflectionStatus = (entry: SubjectEntry) => {
    const target = reflectionIdentity(entry);
    return !reflections.error && target ? reflections.data?.[learningReflectionStatusKey(target.type, target.id)] : undefined;
  };
  const recorded = entries.filter(entry => entry.completed || entry.bestScorePercent != null || entry.native?.quizAttempts?.length || reflectionStatus(entry));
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
    })}</ul> : <p className="py-5 text-sm">No completed activities or results have been recorded for this module.</p>}
  </ReadState></div>;
}
