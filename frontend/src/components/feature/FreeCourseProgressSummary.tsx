import { Link } from 'react-router-dom';
import type { FreeCourseProgress } from '@/api/learnerOverview';
import styles from './FreeCourseProgressSummary.module.css';

const number = new Intl.NumberFormat('en-GB');

export function FreeCourseProgressSummary({ data, href, onRetry }: {
  data: FreeCourseProgress | null; href?: string; onRetry?: () => void;
}) {
  return <section aria-label="Free courses progress" className={styles.section}>
    <h3>{href ? <Link to={href}>Free Courses</Link> : 'Free Courses'}</h3>
    {data ? <>
      <p><strong>{number.format(data.modules.completed)} of {number.format(data.modules.total)}</strong> Modules completed</p>
      <p><strong>{number.format(data.activities.completed)} of {number.format(data.activities.total)}</strong> Activities completed</p>
    </> : <p role="status">Free course progress unavailable.{onRetry && <> <button type="button" onClick={onRetry}>Retry free course progress</button></>}</p>}
  </section>;
}
