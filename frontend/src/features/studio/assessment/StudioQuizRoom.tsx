import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import type { LearnerKind } from '@/api/learnerDetail';
import { useAuth } from '@/hooks/useAuth';
import { QuizActivity } from '@/pages/learner/quiz-take/page';
import type { StudioReadingNavigation } from '../reading/StudioReadingRoom';
import { StudioAssessmentFrame } from './StudioAssessmentFrame';
import { fetchStudioQuizRequirements } from './studioQuizRequirements';
import { ScoreRing } from '../lovable/Art';

export function StudioQuizRoom({ kind, learnerId, componentId, quizId, title, navigation, onBack, onPhaseChange, presentation }: {
  kind: LearnerKind; learnerId: string; componentId: string; quizId?: number | string | null;
  title: string; navigation: StudioReadingNavigation;
  onBack?: () => void; onPhaseChange?: (phase: string) => void;
  presentation?: 'reference';
}) {
  const { auth } = useAuth();
  const navigate = useNavigate();
  const account = auth.account;
  const owner = account?.role === 'learner' && account.subjectType === 'learner' && String(account.subjectId) === learnerId;
  const preview = account?.role === 'staff' || account?.role === 'admin';
  if ((!owner && !preview) || quizId == null) return <p role="alert">This assigned quiz is not available.</p>;
  const weekTitle = new URLSearchParams(navigation.completionHref?.split('?')[1]).get('week');
  return <QuizActivity key={`${account.id}:${kind}:${learnerId}:${componentId}:${quizId}`}
    presentation={presentation === 'reference' ? 'studio-reference' : undefined}
    renderResultSummary={presentation === 'reference' ? result => <div className="studio-quiz-result-summary">
      <ScoreRing percent={(result.grade ?? result.attempt.grade) * 100} passed={result.attempt.passed} size={140} />
      <p className="mt-4 font-display text-4xl">{result.achievedScore ?? result.attempt.achievedScore} <span className="text-muted-foreground">of</span> {result.totalScore ?? result.attempt.totalScore}</p>
      <p className="mt-2 text-lg font-semibold">{result.attempt.passed ? 'Passed' : 'Not Passed'}</p>
      <p className="mt-2 text-sm text-muted-foreground">Attempt {result.attempt.attempt} · {result.attempt.timeTaken}</p>
    </div> : undefined}
    requirementsLoader={fetchStudioQuizRequirements}
    scope={{ kind, id: learnerId, quizId: String(quizId), componentId, readOnly: !owner, weekTitle }}
    onBack={onBack ?? (() => navigate(navigation.pointHref))}
    frame={(content, phase) => <><PhaseNotice phase={phase} onChange={onPhaseChange} />{presentation === 'reference'
      ? <><header className="studio-reference-assessment-heading bg-quiz"><p className="text-xs font-bold uppercase tracking-[0.18em] text-quiz-ink">Quiz</p><h1 className="pr-8 font-display text-2xl font-semibold">{title}</h1></header>{content}</>
      : <StudioAssessmentFrame title={title} type="Quiz" navigation={navigation} navigationEnabled={phase === 'intro' || phase === 'results'}>{content}</StudioAssessmentFrame>}</>} />;
}

function PhaseNotice({ phase, onChange }: { phase: string; onChange?: (phase: string) => void }) {
  useEffect(() => { onChange?.(phase); }, [phase, onChange]);
  return null;
}
