import { LearnerCalendarContent } from '@/pages/learner/calendar/page';
import workspaceStyles from '@/components/feature/WorkspaceDesign.module.css';
import styles from './studioCalendar.module.css';
import { useStudioCoaching } from '../coaching/context';
import { StudioMeetingAction } from '../coaching/StudioCoachingSection';

/** Reuse Tab View's calendar with Studio colours and its existing interactions. */
export default function StudioCalendarPage() {
  const coaching = useStudioCoaching();
  return (
    <div
      className={`dashboard-theme min-w-0 text-[var(--kbc-text)] ${workspaceStyles.shell} ${styles.calendar}`}
      data-workspace-role="learner"
      data-studio-calendar
    >
      <div className="workspace-main">
        <LearnerCalendarContent meetingRecordsReadOnly={coaching?.preview} renderMeetingActions={coaching ? (event, close) => {
          const meeting = coaching.all.find(item => item.key === event.eventKey || item.session.eventKey === event.eventKey || item.session.id === event.id);
          if (meeting) return <StudioMeetingAction meeting={meeting} details onNavigate={close} />;
          // Fail closed while the canonical occurrence is unresolved; never fall back to another booking engine.
          if (event.source === 'mcr' || event.source === 'progress-review') return <p role="status" className="text-sm">{coaching.loading ? 'Loading meeting eligibility…' : 'Meeting eligibility is unavailable.'}</p>;
          return undefined;
        } : undefined} />
      </div>
    </div>
  );
}
