import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { fetchWeeklyLearning } from '@/api/weeklyLearning';
import type { SubjectEntry } from '@/pages/learner/my-learning/learningSummary';
import { nativeHref } from '@/pages/learner/my-learning/subjectLearning';
import { componentContentKind } from '@/utils/learnerJourney';
import { studioActivityStudioHref } from '../learning/model';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';

export function ReviewRecordedActivity({ entry, identity, preview = false }: { entry: SubjectEntry; identity: StudioLearnerIdentity; preview?: boolean }) {
  const navigate = useNavigate();
  const alive = useRef(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [unassigned, setUnassigned] = useState(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const component = entry.native;
  const tab = nativeHref(entry, identity.kind, identity.id);
  if (!tab) return null;
  const supported = component?.moduleId && component.weekId && component.componentId && !component.retired
    && (component.isQuiz || ['reading', 'video', 'audio', 'reflection'].includes(componentContentKind(component.type)));
  const review = async () => {
    if (busy || !component?.moduleId) return;
    setBusy(true); setError('');
    try {
      const plan = await fetchWeeklyLearning(identity.kind, identity.id, { moduleId: component.moduleId, moduleNavigation: true, preferCurrent: false });
      if (!alive.current) return;
      const week = plan.weeks.find(candidate => candidate.moduleId === component.moduleId && candidate.weekId === component.weekId);
      if (week) navigate(studioActivityStudioHref(week, component.componentId!));
      else setUnassigned(true);
    } catch (reason) { if (alive.current) setError(reason instanceof Error ? reason.message : 'Could not open this activity. Please try again.'); }
    finally { if (alive.current) setBusy(false); }
  };
  return <div className="mt-3 text-sm">
    {supported && !unassigned ? <button type="button" className="underline underline-offset-4" disabled={busy} onClick={() => void review()}>{busy ? 'Opening activity…' : 'Review activity'}</button> : !preview && <Link className="underline underline-offset-4" to={tab}>Review in Tab View</Link>}
    {error && <p role="alert" className="mt-2">{error}</p>}
  </div>;
}
