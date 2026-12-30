import { Link } from 'react-router-dom';
import { CalendarDays, CircleAlert, ShieldCheck, Sparkles } from 'lucide-react';
import { useHubQuery } from './location';
import { analysed, percent, status, weeks, type Lecture, type Summary } from './teachingStats';
import s from './TeachingAnalysis.module.css';

type Segment = [label: string, count: number, colour: string, dark?: boolean];

export function Breakdown({ parts }: { parts: Segment[] }) {
  const total = parts.reduce((sum, [, amount]) => sum + amount, 0);
  return <div className={s.breakdown}>
    <div className={s.track} aria-hidden>
      {parts.map(([label, amount, colour, dark]) => amount > 0 &&
        <span key={label} className={dark ? s.darkSegment : undefined} style={{ flex: amount, background: colour }}>
          {amount / total >= .16 && percent(amount, total)}
        </span>)}
    </div>
    <div className={s.legend}>{parts.map(([label, amount, colour]) =>
      <span key={label}><i style={{ background: colour }} />{label} <b>{amount}</b>
        {total > 0 && ' · ' + percent(amount, total)}</span>)}</div>
  </div>;
}

function Trend({ rows }: { rows: Lecture[] }) {
  const data = weeks(rows);
  return <article className={s.panel}>
    <h2>Sessions over time</h2>
    <p>Weekly counts for the latest ten active weeks, starting Monday (UK). The checklist uses ratings without a numeric average.</p>
    {data.length ? <div className={s.plot}>
      {(['analysed', 'held'] as const).map(key => {
        const maximum = Math.max(1, ...data.map(bucket => bucket[key]));
        const title = key === 'held' ? 'Sessions held' : 'AI analyses available';
        const colour = key === 'held' ? 'var(--teal)' : 'var(--primary)';
        return <div key={key}>
          <div className={s.plotKey}><strong><i style={{ background: colour }} />{title}</strong><span>Weekly count</span></div>
          <div className={s.bars}>
            {data.map(bucket => <div key={bucket.date} title={title + ' · ' + bucket.label + ' · ' + bucket[key]}>
              <b><span className="sr-only">{bucket.label} </span>{bucket[key]}</b>
              <span style={{ height: (bucket[key] * 76 / maximum) + '%', background: colour }} />
            </div>)}
          </div>
        </div>;
      })}
      <div className={s.axis}>{data.map(bucket => <span key={bucket.date}>{bucket.label}</span>)}</div>
    </div> : <p>No sessions held in these filters.</p>}
  </article>;
}

export function FindingNotice({ summary }: { summary: Summary }) {
  if (summary.pending) return <p role="status">Checking saved lecture evidence…</p>;
  if (summary.unavailable) return <p role="alert">{summary.unavailable} unified report(s) could not be verified. Findings are incomplete.</p>;
  if (!summary.verified) return <p>No unified reports available for these filters.</p>;
  if (!summary.groups.length) return <p>No Red or Not Met ratings in the verified reports.</p>;
  return null;
}

export function TeachingOverview({ rows, summary }: { rows: Lecture[]; summary: Summary }) {
  const { href } = useHubQuery();
  const total = rows.length;
  const ai = rows.filter(analysed).length;
  const unified = rows.filter(row => row.unified).length;
  const failed = rows.filter(row => status(row) === 'Analysis failed').length;
  const recorded = rows.filter(row => row.recordingLinked).length;
  const absent = rows.filter(row => row.recordingLinked === false).length;
  const concernLink = (id?: string) => href({ list: 'concerns', finding: id || null, origin: null });
  return <>
    <div className={s.metrics}>
      <article className={s.panel}>
        <div className={s.metricHeading}><span><CalendarDays size={19} aria-hidden /></span><h2>Sessions held</h2></div><strong>{total}</strong>
        <p>Actual start and end recorded</p><p><b>{absent}</b> without a linked recording</p>
      </article>
      <article className={s.panel}>
        <div className={s.metricHeading}><span><Sparkles size={19} aria-hidden /></span><h2>AI analyses available</h2></div><strong>{ai}</strong>{total > 0 && <span> of {total} held · {percent(ai, total)}</span>}
        <p><b>{unified}</b> unified · <b>{ai - unified}</b> legacy</p>
        <p>AI average unavailable</p>
      </article>
      <article className={s.panel}>
        <div className={s.metricHeading}><span><ShieldCheck size={19} aria-hidden /></span><h2>Human IQA signed off</h2></div><strong className={s.noScore}>Unavailable</strong>
        <p>Human review status and scores are not linked to teaching sessions.</p>
      </article>
      <article className={s.panel}>
        <div className={s.metricHeading}><span><CircleAlert size={19} aria-hidden /></span><h2>Needs attention</h2></div>
        <strong className={!summary.verified ? s.noScore : ''}>{summary.pending ? 'Checking…' : summary.verified ? summary.affected : 'Unavailable'}</strong>
        {!!summary.verified && !summary.pending && <span> of {summary.verified} verified</span>}
        <p>Sessions with Red or Not Met ratings</p>
        <p><b>{failed}</b> failed analyses counted separately</p>
      </article>
    </div>
    <div className={s.charts}>
      <Trend rows={rows} />
      <article className={s.panel}>
        <h2>Coverage and review status</h2>
        <p>Analysis and recording coverage across the selected sessions.</p>
        <h3>AI analysis · {total} sessions held</h3>
        <Breakdown parts={[['AI analysed', ai, 'var(--primary)', true], ['No completed analysis', total - ai - failed, '#bfc3ce'], ['Analysis failed', failed, '#bd163d', true]]} />
        <h3>Meeting recordings · {total} sessions held</h3>
        <Breakdown parts={[['Linked', recorded, 'var(--teal)'], ['No link', absent, '#bcc2cf'],
          ...(total > recorded + absent ? [['Unknown', total - recorded - absent, '#1d265a', true] as Segment] : [])]} />
        <Link to={href({ list: 'sessions' })}>Open the session list →</Link>
      </article>
    </div>
    <article className={s.panel}>
      <div className={s.row}><h2>Priority concerns</h2><Link to={concernLink()}>All quality concerns →</Link></div>
      <p>Red and Not Met findings from verified unified reports, grouped by criterion. Human confirmation is unavailable.</p>
      <FindingNotice summary={summary} />
      {!!summary.groups.length && <div className={s.priorities}>{summary.groups.slice(0, 3).map(group => {
        const { item } = group[0];
        return <section key={item.id}><h3>{item.title}</h3>
          <p><b>{group.length}</b> {group.length === 1 ? 'finding' : 'findings'} · {item.source === 'Measured' ? 'Measured timing' : 'AI observation'}</p>
          <Link to={concernLink(item.id)}>View findings →</Link></section>;
      })}</div>}
    </article>
  </>;
}
