import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { feedbackApi, type FeedbackFormType } from '@/api/feedback';
import { LoadingSkeleton } from '@/components/feature/LoadingSkeleton';
import { FeedbackEntryCard } from '@/features/feedback/FeedbackEntryCard';
import { FEEDBACK_TYPE_LABELS } from '@/features/feedback/feedbackDashboardData';
import { useAuth } from '@/hooks/useAuth';
import { assignedFeedbackPath, assignedFeedbackRole, assignedFeedbackType, latestLearnerFeedbackPath } from '@/lib/assignedFeedback';

export default function AssignedFeedbackPage() {
  const { formType: routeType } = useParams();
  const formType = assignedFeedbackType(routeType);
  const { auth } = useAuth();
  const account = auth.account;

  if (!formType) return <FeedbackNotice message="This feedback link is unavailable." />;
  const expectedRole = assignedFeedbackRole(formType);
  if (!account || account.role !== expectedRole || account.subjectType !== expectedRole) {
    return <FeedbackNotice title={FEEDBACK_TYPE_LABELS[formType]} message={`Sign in with your ${expectedRole} account to open this feedback.`}
      returnPath={assignedFeedbackPath(formType)} returnLabel="Use a different email" />;
  }
  return <AssignedFeedback key={`${account.subjectId}:${formType}`} formType={formType} subjectId={account.subjectId} />;
}

function FeedbackNotice({ title = 'Assigned feedback', message, returnPath = '/', returnLabel = 'Go to your workspace', retry }: {
  title?: string; message: string; returnPath?: string; returnLabel?: string; retry?: () => void;
}) {
  return <FeedbackEntryCard title={title}>
    <p role={retry ? 'alert' : 'status'} className="mt-4 text-sm text-foreground-700">{message}</p>
    <div className="mt-4 flex flex-wrap gap-4 text-sm font-semibold text-primary-700">
      {retry && <button type="button" onClick={retry}>Try again</button>}
      <Link to={returnPath}>{returnLabel}</Link>
    </div>
  </FeedbackEntryCard>;
}

function AssignedFeedback({ formType, subjectId }: { formType: FeedbackFormType; subjectId: number }) {
  const navigate = useNavigate();
  const [state, setState] = useState<'loading' | 'empty' | 'error'>('loading');
  const [attempt, setAttempt] = useState(0);
  const employer = assignedFeedbackRole(formType) === 'employer';
  const title = FEEDBACK_TYPE_LABELS[formType];
  const back = employer ? `/employers/${subjectId}/feedback` : '/learner/feedback';

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        let destination: string | null;
        if (employer) {
          const { forms: [latest] } = await feedbackApi.employerForms(String(subjectId));
          destination = latest ? `${back}/${latest.id}` : null;
        } else if (formType === 'event_rsvp') {
          const { token } = await feedbackApi.latestAssignedRsvp();
          destination = token ? `/event-rsvp#${new URLSearchParams({ token })}` : null;
        } else {
          const { forms } = await feedbackApi.myForms();
          destination = latestLearnerFeedbackPath(forms, formType);
        }
        if (!active) return;
        if (destination) navigate(destination, { replace: true });
        else setState('empty');
      } catch {
        if (active) setState('error');
      }
    }
    void load();
    return () => { active = false; };
  }, [attempt, back, employer, formType, navigate, subjectId]);

  if (state === 'loading') return <LoadingSkeleton label="Opening your assigned feedback…" variant="rows" />;
  if (state === 'error') return <FeedbackNotice title={title} message="Could not load your feedback." returnPath={back} returnLabel="View your feedback"
    retry={() => { setState('loading'); setAttempt(value => value + 1); }} />;
  return <FeedbackNotice title={title} message="You have no available feedback of this type." returnPath={back} returnLabel="View your feedback" />;
}
