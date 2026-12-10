import { useNavigate } from 'react-router-dom';
import type { LearnerKind } from '@/api/learnerDetail';
import { useAuth } from '@/hooks/useAuth';
import { QuizActivity } from '@/pages/learner/quiz-take/page';
import type { StudioReadingNavigation } from '../reading/StudioReadingRoom';
import { StudioAssessmentFrame } from './StudioAssessmentFrame';
import { fetchStudioQuizRequirements } from './studioQuizRequirements';

export function StudioQuizRoom({ kind, learnerId, componentId, quizId, title, navigation }: {
  kind: LearnerKind; learnerId: string; componentId: string; quizId?: number | string | null;
  title: string; navigation: StudioReadingNavigation;
}) {
  const { auth } = useAuth();
  const navigate = useNavigate();
  const account = auth.account;
  const owner = account?.role === 'learner' && account.subjectType === 'learner' && String(account.subjectId) === learnerId;
  const preview = account?.role === 'staff' || account?.role === 'admin';
  if ((!owner && !preview) || quizId == null) return <p role="alert">This assigned quiz is not available.</p>;
  const weekTitle = new URLSearchParams(navigation.completionHref?.split('?')[1]).get('week');
  return <QuizActivity key={`${account.id}:${kind}:${learnerId}:${componentId}:${quizId}`}
    requirementsLoader={fetchStudioQuizRequirements}
    scope={{ kind, id: learnerId, quizId: String(quizId), componentId, readOnly: !owner, weekTitle }}
    onBack={() => navigate(navigation.pointHref)}
    frame={(content, phase) => <StudioAssessmentFrame title={title} type="Quiz" navigation={navigation}
      navigationEnabled={phase === 'intro' || phase === 'results'}>{content}</StudioAssessmentFrame>} />;
}
