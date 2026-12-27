import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AppIcon } from '@/components/feature/AppIcon';
import { readUnmatchedAttendance, type ReviewSummary } from '@/features/coach/attendance/api/unmatchedAttendance';
import styles from './attendanceReviewCard.module.css';

export function AttendanceReviewCard({ identity, enabled }: { identity: string; enabled: boolean }) {
  const [state, setState] = useState<{ identity: string; summary?: ReviewSummary; error?: boolean }>();
  const [retry, setRetry] = useState(0);
  const current = state?.identity === identity ? state : undefined;
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    setState(undefined);
    readUnmatchedAttendance('summary=1').then(data => {
      if (!data.summary) throw new Error('Review count unavailable');
      if (active) setState({ identity, summary: data.summary });
    }).catch(() => { if (active) setState({ identity, error: true }); });
    return () => { active = false; };
  }, [identity, enabled, retry]);
  const summary = current?.summary;
  const clear = summary?.participants === 0;
  return <section className={styles.card} aria-labelledby="attendance-review-title" data-clear={clear || undefined}>
    <span className={styles.icon} aria-hidden="true"><AppIcon name={clear ? 'ri-checkbox-circle-line' : 'ri-user-search-line'} /></span>
    <div className={styles.copy}>
      <div className={styles.titleRow}><h2 id="attendance-review-title">{clear ? 'Attendance review' : 'Attendance needs review'}</h2>
        {summary && <span className={styles.badge}>{clear ? 'Up to date' : `${summary.participants} to review`}</span>}</div>
      <p>{clear ? 'No identities confirmed as belonging to your learners need review.'
        : 'Review Teams identities confirmed as belonging to your learners.'}</p>
      <div className={styles.detail} aria-live="polite">
        {!current && <span>Checking attendance reviews…</span>}
        {summary && !clear && <span>{summary.participants} unmatched {summary.participants === 1 ? 'identity' : 'identities'} across {summary.sessions} {summary.sessions === 1 ? 'session' : 'sessions'}</span>}
        {current?.error && <span>Review count unavailable. <button type="button" onClick={() => setRetry(value => value + 1)}>Retry</button></span>}
      </div>
    </div>
    <Link to="/coach/attendance/unmatched" className={styles.action}>{clear ? 'View reviews' : 'Review attendance'} <AppIcon name="ri-arrow-right-line" /></Link>
  </section>;
}
