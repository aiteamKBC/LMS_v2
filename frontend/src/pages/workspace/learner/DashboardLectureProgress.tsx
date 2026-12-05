import type { useLectureProgress } from '@/hooks/useLectureProgress';
import { lectureProgressBreakdown } from '@/pages/learner/attendance/lectureProgress';
import { DashboardProgressStat } from './DashboardProgressStat';

export function DashboardLectureProgress({ read, href }: { read: ReturnType<typeof useLectureProgress>; href: string }) {
  const progress = read.progress;
  const stat = <DashboardProgressStat href={href} label="Lecture progress" value={progress ? String(progress.attended) : '—'}
      summary={progress ? `${progress.attended} / ${progress.total} lectures attended` : 'Lecture progress unavailable'}
      valueLabel="Attended" targetValue={progress ? String(progress.total) : '—'} targetLabel="Whole programme lectures"
      percent={progress?.percent ?? null} accent="green" loading={read.loading}
      description={progress ? `Whole programme · ${lectureProgressBreakdown(progress)}` : undefined} />;
  return read.error ? <div>{stat}<p role="alert" className="mt-1 text-xs text-foreground-500">Lecture progress could not refresh. <button type="button" onClick={read.refresh} className="underline">Retry lectures</button></p></div> : stat;
}
