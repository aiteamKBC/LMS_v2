import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { fetchCoachImportedReviews, type CoachImportedReviewLearner } from '@/api/coachImportedReviews';
import { reviewInstancePath } from './reviewInstanceNavigation';

type Family = 'mcm' | 'progress-review' | 'other';

const PROGRESS_TYPES = new Set(['progress review', 'progress review (+ skills radar)']);

/** Keeps confirmed-absent Aptem records reachable without counting them as current work. */
export function CoachImportedArchive({ family }: { family: Family }) {
  const [open, setOpen] = useState(false);
  const [learners, setLearners] = useState<CoachImportedReviewLearner[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open || learners !== null) return;
    const controller = new AbortController();
    fetchCoachImportedReviews(controller.signal, 'absent')
      .then(setLearners)
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load Aptem history.');
      });
    return () => controller.abort();
  }, [learners, open]);

  const reviews = useMemo(() => learners?.flatMap(learner => {
    const candidates = family === 'mcm' ? learner.mcm : learner.reviews;
    return candidates.filter(review => {
      if (review.modernVisibility !== 'absent') return false;
      const progress = PROGRESS_TYPES.has(review.type.trim().toLowerCase());
      return family === 'mcm' || (family === 'progress-review' ? progress : !progress);
    }).map(review => ({ learner, review }));
  }) || [], [family, learners]);

  return <section className="rounded-xl border border-foreground-200 bg-white p-4" aria-label="Aptem review history">
    <button type="button" aria-expanded={open} onClick={() => setOpen(value => !value)} className="text-sm font-semibold text-primary-700 underline underline-offset-2">
      {open ? 'Hide' : 'View'} reviews removed from current Aptem lists
    </button>
    {open && <div className="mt-4 space-y-3">
      <p className="text-xs text-foreground-600">These records and any saved LMS review work remain available here. They are excluded from current counts and booking.</p>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {!error && learners === null && <p className="text-sm text-foreground-600">Loading Aptem history…</p>}
      {!error && learners !== null && reviews.length === 0 && <p className="text-sm text-foreground-600">No removed reviews in this category.</p>}
      {reviews.map(({ learner, review }) => <div key={`${learner.id}:${review.id}`} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-foreground-200 p-3 text-sm">
        <div><strong className="block text-foreground-900">{review.name || review.type}</strong><span className="text-foreground-600">{learner.name} · {review.type} · {review.completedDate || review.plannedDate || 'Date unavailable'}</span></div>
        <Link to={reviewInstancePath(`imported-review:${review.aptemReviewId}`)} className="font-semibold text-primary-700 underline underline-offset-2">View review</Link>
      </div>)}
    </div>}
  </section>;
}
