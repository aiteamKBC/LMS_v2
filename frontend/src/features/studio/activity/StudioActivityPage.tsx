import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import { StudioActivityNavigation, StudioAdjacentActivities } from '../shared/StudioActivityNavigation';
import { partitionHomeResources, weeklyCompanionResources } from '../home/weeklyResources';
import { StudioWeeklyResources } from '../shared/StudioWeeklyResources';
import { pointTopicTitle } from '../week/presentation';
import { StudioActivityFacts } from '../progress/StudioProgress';
import { Check, Circle, ExternalLink } from 'lucide-react';
import { useRef, type ReactElement } from 'react';
import { Link, useParams } from 'react-router-dom';
import { studentWeekId } from '@/api/weeklyLearning';
import {
  studioActivityHref,
  studioActivityStudioHref,
  studioActivityType,
  studioPointHref,
  studioStatusLabel,
  studioUngroupedActivities,
  studioWeekGroups,
  studioWeekHref,
} from '../learning/model';
import { StudioLearningEmpty, StudioLearningError, StudioLearningLoading } from '../learning/StudioLearning';
import { useStudioHome } from '../home/useStudioHome';
import { StudioReadingRoom } from '../reading/StudioReadingRoom';
import { StudioMediaRoom } from '../media/StudioMediaRoom';
import { StudioQuizRoom } from '../assessment/StudioQuizRoom';
import { StudioReflectionRoom } from '../assessment/StudioReflectionRoom';
import { componentContentKind } from '@/utils/learnerJourney';
import styles from './studioActivity.module.css';

export default function StudioActivityPage() {
  const { moduleId, weekId, pointId, activityId } = useParams<{
    moduleId: string; weekId: string; pointId?: string; activityId: string;
  }>();
  // Weekly resource roles need the same editorial metadata as Home/Week/Point.
  const learning = useStudioHome();
  const reading = useRef<{ key: string; room: ReactElement } | null>(null);
  const readingKey = JSON.stringify([learning.identity?.kind, learning.identity?.id, moduleId, weekId, pointId, activityId]);
  const retainedReading = reading.current?.key === readingKey ? reading.current.room : null;
  const readingFrame = (room: ReactElement, message?: string) => <>
    {message ? <p role="status">{message}</p> : null}
    {room}
  </>;
  const retry = () => { learning.weekly.refresh(); learning.points.refresh(); };

  if (!learning.identity) return <StudioLearningError message="We could not verify the learner linked to this account." onRetry={retry} />;
  if ((learning.weekly.loading && !learning.weekly.real) || (learning.points.loading && !learning.points.data)) {
    // Completion invalidates the week cache. Keep the active lifecycle mounted
    // while navigation revalidates, including its committed result and drafts.
    return retainedReading ? readingFrame(retainedReading, 'Refreshing your learning overview…') : <StudioLearningLoading />;
  }
  const error = learning.weekly.loadError || learning.points.error;
  if (error) return retainedReading
    ? readingFrame(retainedReading, `Your learning overview could not refresh. ${error}`)
    : <StudioLearningError message={error} onRetry={retry} />;

  const plan = learning.weekly.real;
  const week = plan?.weeks.find(candidate => candidate.moduleId === moduleId && studentWeekId(candidate) === weekId) ?? null;
  const selected = plan?.selectedWeek ?? null;
  const activity = selected?.activities.find(candidate => String(candidate.id) === String(activityId)) ?? null;
  if (!plan || !week || !selected || selected.weekId !== week.id || !activity || !activityId) {
    return <StudioLearningEmpty title="This assigned activity is not available" />;
  }

  const groups = studioWeekGroups(week, selected, learning.points.data);
  const authoredGroup = groups.find(group => group.point?.id === pointId);
  const ungrouped = studioUngroupedActivities(week, selected, learning.points.data);
  const currentGroup = pointId ? authoredGroup : groups.find(group => group.activities.some(item => item.id === activity.id));
  if (pointId && (!authoredGroup || !authoredGroup.activities.some(item => item.id === activity.id))) {
    return <StudioLearningEmpty title="This assigned activity is not available" />;
  }
  if (!pointId && !currentGroup && !ungrouped.some(item => item.id === activity.id)) {
    return <StudioLearningEmpty title="This assigned activity is not available" />;
  }

  const activityHref = studioActivityHref(learning.identity.kind, learning.identity.id, activity, week.title);
  const ordered = currentGroup?.activities ?? ungrouped;
  const index = ordered.findIndex(item => item.id === activity.id);
  const previous = ordered[index - 1];
  const next = ordered[index + 1];
  const partition = partitionHomeResources(week, selected, learning.points.data);
  const teachingGroups = partition.groups;
  const companions = weeklyCompanionResources(partition.resources, String(activity.id));
  const relatedResources = companions.length ? <StudioWeeklyResources week={week} groups={companions} /> : undefined;
  const teachingGroup = teachingGroups.find(group => group.activities.some(item => item.id === activity.id));
  const pointTitle = teachingGroup ? pointTopicTitle(teachingGroup) : undefined;
  const pointHref = teachingGroup?.point ? studioPointHref(week, teachingGroup.point.id) : studioWeekHref(week);
  const navigation = {
    weekHref: studioWeekHref(week), pointHref, pointLabel: pointTitle ?? 'Ungrouped activities', eyebrow: '', completionHref: activityHref,
    previous: previous ? { href: studioActivityStudioHref(week, previous.id, teachingGroup?.point?.id), title: previous.title, expectedHours: previous.expectedHours } : undefined,
    next: next ? { href: studioActivityStudioHref(week, next.id, teachingGroup?.point?.id), title: next.title, expectedHours: next.expectedHours } : undefined,
  };

  const contentKind = componentContentKind(activity.type);
  if (activity.isQuiz || ['reading', 'video', 'audio', 'reflection'].includes(contentKind)) {
    const Room = activity.isQuiz ? StudioQuizRoom : contentKind === 'reading' ? StudioReadingRoom
      : contentKind === 'reflection' ? StudioReflectionRoom : StudioMediaRoom;
    const roomTitle = activity.isQuiz ? 'Quiz' : contentKind === 'reading' ? 'Reading Room' : studioActivityType(activity.type, false);
    const pointIndex = teachingGroup ? teachingGroups.indexOf(teachingGroup) : -1;
    const room = (
      <>
      <StudioActivityFacts activity={activity} />
      <Room
        key={activity.id}
        kind={learning.identity.kind}
        learnerId={learning.identity.id}
        componentId={String(activity.id)}
        quizId={activity.quizId}
        title={activity.title}
        relatedResources={relatedResources}
        navigation={{ ...navigation, eyebrow: pointIndex >= 0 ? `Point ${String(pointIndex + 1).padStart(2, '0')} · ${roomTitle}` : roomTitle }}
      />
      </>
    );
    reading.current = { key: readingKey, room };
    return readingFrame(room);
  }

  return (
    <div className={styles.page}>
      <StudioActivityNavigation navigation={navigation} />
      <section className={styles.hero} aria-labelledby="studio-activity-title">
        <div>
          <p>{studioActivityType(activity.type, activity.isQuiz)}</p>
          <h1 id="studio-activity-title">{activity.title}</h1>
          <StudioRequiredBadge hours={activity.expectedHours} />
          <span>{week.title}{pointTitle ? ` · ${pointTitle}` : ''}</span>
        </div>
        <span className={styles.status} data-status={activity.status}>
          {activity.status === 'completed' ? <Check aria-hidden="true" /> : <Circle aria-hidden="true" />}
          {studioStatusLabel(activity.status)}
        </span>
      </section>
      <div className={styles.contentGrid}>
        <section className={styles.card} aria-labelledby="studio-activity-summary-title">
          <p className={styles.eyebrow}>Assigned learning</p>
          <h2 id="studio-activity-summary-title">Continue this activity in Tab View</h2>
          <p className={styles.copy}>Studio keeps the canonical activity identity and status here. The existing learner activity experience handles reading, media, quiz, assignment and reflection interactions.</p>
          {activityHref ? (
            <Link className={styles.primaryAction} to={activityHref} target="_blank" rel="noopener noreferrer">
              Open in Tab View <ExternalLink aria-hidden="true" />
            </Link>
          ) : <p className={styles.unavailable}>This activity is not currently available to open.</p>}
        </section>
        <aside className={styles.card} aria-label="Activity progress">
          <p className={styles.eyebrow}>Canonical status</p>
          <strong className={styles.progressValue}>{studioStatusLabel(activity.status)}</strong>
          {activity.expectedHours != null && <span className={styles.metric}>{activity.expectedHours} planned hours</span>}
          {activity.actualHours != null && <span className={styles.metric}>{activity.actualHours} actual hours</span>}
        </aside>
      </div>
      <StudioAdjacentActivities navigation={navigation} />
    </div>
  );
}
