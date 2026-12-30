import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, ClipboardCheck, ClipboardList, GraduationCap, Headphones, MessageSquare, Ticket } from 'lucide-react';
import type { LiveData } from './liveData';
import { analysed, held } from './teachingStats';
import { calls, filteredFeedback, plans, sessions, teaching, tickets, dateLabel } from './previewData';
import { Refresh } from './ui';
import styles from './QualityHub.module.css';

const destination = (page: string, extra: Record<string, string> = {}) =>
  '?' + new URLSearchParams({ mode: 'manager', page, ...extra });

function Priority({ title, icon: Icon, source, value, total, label, description, to, children, tone = 'red' }: {
  title: string;
  icon: typeof ClipboardCheck;
  source: string;
  value: number | undefined;
  total?: number;
  label: string;
  description: string;
  to: string;
  children?: ReactNode;
  tone?: 'red' | 'teal';
}) {
  return <article className={styles.managerPriority} aria-label={title}>
    <span className={styles.managerPriorityIcon}><Icon size={21} aria-hidden="true" /></span>
    <div className={styles.managerPriorityBody}>
      <div className={styles.managerPriorityTitle}><h3>{title}</h3><span>{source}</span></div>
      <p className={styles.managerPriorityScope}>{description}</p>
      {value === undefined ? <p className={styles.managerUnavailable} role="status">This summary is unavailable. Open the section to try again.</p> : <>
        <p className={styles.managerPriorityValue} data-tone={value === 0 ? 'neutral' : tone}>
          <strong>{value.toLocaleString()}</strong><span>{label}</span>
        </p>
        {total !== undefined && total > 0 && <div className={styles.managerPriorityTrack} aria-hidden="true" data-tone={tone}>
          <span style={{ width: `${Math.min(100, value / total * 100)}%` }} />
        </div>}
      </>}
      {children && <div className={styles.managerPriorityNote}>{children}</div>}
    </div>
    <Link className={styles.managerOpen} to={to} aria-label={`Open ${title}`}>Open <ArrowRight size={17} aria-hidden="true" /></Link>
  </article>;
}

export function ManagerToday({ data, preview = false, unavailable = [] }: {
  data?: Partial<LiveData>;
  preview?: boolean;
  unavailable?: string[];
}) {
  const feedback = preview ? filteredFeedback(new URLSearchParams()) : data?.responses
    ? filteredFeedback(new URLSearchParams(), data.responses) : undefined;
  const recordings = preview ? calls.filter(call => call.answered) : data?.calls?.flatMap(call => call.recordings);
  const rated = recordings?.filter(recording => recording.rating && recording.rating !== 'Not rated');
  const lessons = preview ? teaching : data?.teaching?.filter(held);
  const analysedLessons = preview ? teaching.filter(row => ['Green', 'Amber', 'Red'].includes(row.score)).length
    : lessons?.filter(analysed).length;
  const work = [
    { key: 'tickets' as const, label: 'Tickets', icon: Ticket, to: destination('tickets'), count: preview ? tickets.length : data?.tickets?.length },
    { key: 'plans' as const, label: 'Action plans', icon: ClipboardList, to: destination('plans'), count: preview ? plans.length : data?.plans?.length },
    { key: 'findings' as const, label: 'Internal findings', icon: ClipboardCheck, to: destination('feedback', { tab: 'findings' }), count: preview ? tickets.length : data?.findings?.length },
  ];
  return <>
    <div className={styles.managerTodayHeading}>
      <div><h2>Review priorities</h2><p>Choose an area to review its reports and supporting evidence.</p></div>
      <Refresh />
    </div>
    {unavailable.length > 0 && <p className={styles.managerPartial} role="alert">
      Some summaries could not be loaded. Available results are shown below; missing results are not counted as zero.
    </p>}
    <div className={styles.managerTodayGrid}>
      <section className={styles.managerPriorityCard} aria-label="Review priorities">
        {(['PR', 'MCM'] as const).map(kind => {
          const complete = preview ? sessions.filter(row => row.kind === kind && row.state === 'Completed')
            : data?.sessions?.filter(row => row.kind === kind && row.endedLms && row.date >= (data.start || '') && row.answers.length > 0);
          const red = complete?.filter(row => 'answers' in row
            ? row.answers.some(answer => answer.rag === 'red') : row.sampleCriteria.includes('red')).length;
          const history = preview ? sessions.filter(row => row.kind === kind && row.review === 'Signed').length
            : data?.history?.filter(row => row.kind === kind).length;
          return <Priority key={kind} title={kind === 'PR' ? 'Progress reviews (PR)' : 'Monthly coaching (MCM)'}
            icon={kind === 'PR' ? ClipboardCheck : MessageSquare} source="AI reports" value={red} total={complete?.length}
            label={`of ${complete?.length ?? '—'} completed reports include red criteria`}
            description={preview ? 'Sample completed reports' : `New Criteria · Completed LMS sessions${data?.start ? ' · From ' + dateLabel(data.start) : ''}`}
            to={destination('analytics', { tab: 'ai', kind, criteria: 'new', meetings: 'ended' })}>
            <Link to={destination('analytics', { tab: 'human', kind })}>
              {history === undefined ? 'Human review summary unavailable' : `${history} ${preview ? 'signed sample' : 'historical human'} reviews`}
              <ArrowRight size={14} aria-hidden="true" />
            </Link>
            <span>Human reviews are a separate set{!preview && ' and retain their original statuses'}.</span>
          </Priority>;
        })}
        <Priority title="Live teaching" icon={GraduationCap} source="AI coverage" tone="teal"
          value={analysedLessons} total={lessons?.length} label={`of ${lessons?.length ?? '—'} ${preview ? 'sample' : 'held'} sessions have an AI analysis`}
          description="All available teaching sessions · Open for review details" to={destination('teaching')}>
          Coverage describes available analyses, not teaching quality.
        </Priority>
        <Priority title="Call quality" icon={Headphones} source="AI ratings" value={rated?.filter(row => row.rating === 'Bad').length}
          total={rated?.length} label={`of ${rated?.length ?? '—'} rated recordings are rated bad`}
          description="All available call recordings · Unrated recordings excluded" to={destination('calls')}>
          A recording rating is separate from a human review.
        </Priority>
        <Priority title="Feedback" icon={MessageSquare} source="Respondents" value={feedback?.filter(row => row.sentiment === 'Negative').length}
          total={feedback?.length} label={`of ${feedback?.length ?? '—'} responses are classified negative`}
          description="All available feedback · (T) forms excluded, as in Feedback" to={destination('feedback', { tab: 'responses' })} />
        <p className={styles.managerTotalsNote}>Each section has its own source and scope. These figures are not added together.</p>
      </section>
      <div className={styles.managerTodayAside}>
        <section className={styles.managerWorkCard} aria-labelledby="manager-follow-up-title">
          <h2 id="manager-follow-up-title">Follow-up work</h2><p>Recorded work across all statuses.</p>
          {work.map(({ key, label, icon: Icon, count, to }) => <Link key={key} className={styles.managerWorkLink} to={to}
            aria-label={`${label}: ${count === undefined ? 'Unavailable' : count + ' recorded'}`}>
            <Icon size={19} aria-hidden="true" /><span>{label}</span>
            <strong>{count === undefined ? 'Unavailable' : count.toLocaleString()}</strong><ArrowRight size={16} aria-hidden="true" />
          </Link>)}
          <p className={styles.managerWorkNote}>{preview ? 'Sample work only. No changes are saved.' : 'Open an area to check its records, owners and due dates.'}</p>
        </section>
        <section className={styles.managerGuide} aria-labelledby="manager-guide-title">
          <h2 id="manager-guide-title">A simple place to start</h2>
          <ol><li>Choose an area that needs attention.</li><li>Open a report and check the evidence.</li><li>Review the related follow-up work.</li></ol>
          <Link to={destination('reports')}>Browse PR &amp; MCM reviews <ArrowRight size={16} aria-hidden="true" /></Link>
        </section>
      </div>
    </div>
  </>;
}
