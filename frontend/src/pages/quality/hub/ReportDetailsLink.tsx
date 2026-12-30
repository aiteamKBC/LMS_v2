import { Eye } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import { PR_MCM_START_DAY, type Session } from './liveData';
import { teamReports } from './location';

export function ReportDetailsLink({ session, className }: { session: Session; className?: string }) {
  const [params] = useSearchParams();
  if (params.get('mode') === 'team' || !session.matched || !session.endedLms || !session.detailAvailable ||
      !session.date || session.date < PR_MCM_START_DAY || !session.answers.length) return null;
  return (
    <Link className={className} to={teamReports(session.kind, session.id)}
      state={{ reportOrigin: params.toString(), direct: true }}
      title="View the recording, criteria and moments in read-only mode"
      aria-label="View details · Open in Quality Team · Read-only">
      <Eye size={16} aria-hidden="true" /> View details
    </Link>
  );
}
