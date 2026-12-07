import { upcomingSchedule } from '@/api/learnerOverview';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { useStudioLearning } from '../learning/useStudioLearning';

export function useStudioHome() {
  const learning = useStudioLearning();
  const upcoming = useLiveLearnerRead(
    learning.identity?.kind,
    learning.identity?.id,
    !!learning.identity,
    upcomingSchedule.read,
    upcomingSchedule.peek,
  );
  return { ...learning, upcoming };
}
