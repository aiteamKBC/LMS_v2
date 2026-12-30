import { useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { X } from 'lucide-react';
import { checked, coverage, forms, formTitle, impactLink, monthly, number, percent, selection, subset, sum,
  type Bucket, type Group, type Page, type Results, type Snapshot, type Source } from './impactData';
import s from './Impact.module.css';

const methods = {
  sessions: {
    title: 'AI assessment', measure: 'Green criteria', base: 'rated criteria',
    source: 'Quality Hub · New Criteria AI reports',
    definition: 'Green ratings divided by all rated criteria in completed, current reports. Each criterion counts once. Missed sessions and superseded reports are excluded.',
    dates: 'Session date', unit: 'completed reports',
  },
  history: {
    title: 'Historical human IQA', measure: 'Green or Gold criteria', base: 'rated criteria',
    source: 'Coaching Sessions · Historical human IQA',
    definition: 'Green and Gold ratings divided by all rated criteria in completed reviews. Drafts are excluded. These historical reviews do not indicate current sign-off.',
    dates: 'Review start date', unit: 'completed reviews',
  },
  feedback: {
    title: 'Respondent feedback', measure: 'Positive responses', base: 'completed responses',
    source: 'LMS · Feedback classifications',
    definition: 'Responses classified as positive divided by all completed responses, including neutral, negative and unscored responses. Dashboard test forms are excluded. A respondent may submit more than one form.',
    dates: 'Submission date', unit: 'completed responses',
  },
  calls: {
    title: 'Call quality', measure: 'Good or Excellent recordings', base: 'rated recordings',
    source: 'Engagement · Matched calls and AI recording ratings',
    definition: 'Good and Excellent recordings divided by all recordings with a categorical AI rating. Each call can have several recordings. A call with at least one rated recording counts once as an AI-rated call. Numeric-only scores are separate.',
    dates: 'Call start date', unit: 'matched calls',
  },
  teaching: {
    title: 'Live teaching', measure: 'AI analysis coverage', base: 'held sessions',
    source: 'Curriculum · Live sessions and teaching reports',
    definition: 'Held sessions with a completed AI analysis divided by sessions with verified actual start and end times. A session counts once, including where both unified and legacy reports exist. Coverage measures analysis availability.',
    dates: 'Actual start date', unit: 'held sessions',
  },
};

export function Trend({ rows, title, filter = false }: { rows: Bucket[]; title: string; filter?: boolean }) {
  const [choice, choose] = useState('');
  const types = forms(rows);
  const group = types.some(t => t.group === choice) ? choice : '';
  const points = monthly(group ? rows.filter(r => r.group === group) : rows);
  return <>
    {filter && types.length > 0 && <label className={s.field}>Form type
      <select value={group} onChange={e => choose(e.target.value)}>
        <option value="">All form types</option>
        {types.map(t => <option key={t.group} value={t.group}>{formTitle(t.group)}</option>)}
      </select>
    </label>}
    <div className={s.panel}>
      <h3>{title} by month</h3>
      {!points.some(p => p.base) ? <p>Insufficient dated evidence for a trend.</p> : <>
        <p>Months without eligible results appear as gaps.</p>
        <div className={s.chart}>
          <ResponsiveContainer width="100%" height="100%" minWidth={0}>
            <LineChart data={points} margin={{ top: 10, right: 19, bottom: 4, left: 0 }}>
              <CartesianGrid vertical={false} strokeDasharray="3 3" stroke="#d9d7dd"/>
              <XAxis dataKey="label" tickLine={false} minTickGap={15} fontSize={12}/>
              <YAxis ticks={[0,25,50,75,100]} domain={[0,100]} width={48} unit="%" fontSize={12} tickLine={false}/>
              <Tooltip formatter={(value, _, item) => [Number(value).toFixed(1) + '% (' + item.payload.positive + ' of ' + item.payload.base + ')', title]} />
              <Line type="linear" dataKey="value" name={title} stroke="#00757b" strokeWidth={3}
                dot={{ r: 4, fill: 'white', strokeWidth: 2 }} connectNulls={false} isAnimationActive={false}/>
            </LineChart>
          </ResponsiveContainer>
        </div>
        <details><summary>Monthly evidence</summary>
          {points.map(pt => <p key={pt.label}>{pt.label} · {pt.base
            ? percent(pt.positive, pt.base) + ' · ' + number(pt.positive) + ' of ' + number(pt.base)
            : 'Insufficient evidence'}</p>)}
        </details>
      </>}
    </div>
  </>;
}

function Evidence({ source, data, rows, title, period }: {
  source: Source; data: Snapshot; rows: Bucket[]; title: string; period: string;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const top = useRef(0);
  const method = methods[source];
  const counts = sum(rows);
  return <>
    <button className={s.textLink} ref={opener} onClick={() => {
      top.current = window.scrollY;
      dialog.current?.showModal();
    }}>View evidence</button>
    <dialog className={s.evidence} ref={dialog} aria-label={title + ' evidence'} onClose={() => {
      opener.current?.focus({ preventScroll: true });
      window.scrollTo({ top: top.current, behavior: 'instant' });
    }}>
      <div className={s.sectionTitle}>
        <h2>{title}</h2>
        <button className={s.outline} aria-label="Close evidence" onClick={() => dialog.current?.close()}><X size={16}/></button>
      </div>
      <h3>Method &amp; sources</h3>
      <dl>
        <dt>Source</dt><dd>{method.source}</dd>
        <dt>Period</dt><dd>{period} · {method.dates} (UK)</dd>
        <dt>Coverage</dt><dd>{coverage(rows)} · {number(counts.total)} {method.unit}</dd>
        <dt>{method.measure}</dt><dd>{counts.base ? percent(counts.positive, counts.base) + ' · ' : ''}
          {number(counts.positive)} of {number(counts.base)} {method.base}</dd>
        <dt>Definition</dt><dd>{method.definition}</dd>
        <dt>Data checked</dt><dd>{checked(data.asOf)} · Source refresh time unavailable</dd>
      </dl>
    </dialog>
  </>;
}

function Result({ source, data, rows, title, period }: {
  source: Source; data: Snapshot; rows: Bucket[]; title: string; period: string;
}) {
  const counts = sum(rows);
  return <article className={s.result}>
    <div><h3>{title}</h3><strong>{percent(counts.positive, counts.base)}</strong></div>
    {!!counts.base && <progress aria-label={title} value={counts.positive} max={counts.base}/>}
    <p>{number(counts.positive)} of {number(counts.base)} {source === 'feedback' ? 'positive' : methods[source].base}</p>
    <Evidence {...{ source, data, rows, title, period }}/>
  </article>;
}

function Breakdown({ source, results, kind }: { source: Source; results: Results; kind?: Group }) {
  const [params, setParams] = useSearchParams();
  const data = results[source];
  const method = methods[source];
  const period = selection(params, kind).label;
  const form = source === 'feedback' ? params.get('form') : '';
  const trend = params.get('tab') === 'trends';
  if (!data || data === 'failed') return <div className={s.panel} role="status">{method.title} · {data ?
    'Read failed. Use Refresh data to try again.' : 'Loading…'}</div>;
  const all = subset(data, params, kind);
  const rows = form ? all.filter(r => r.group === form) : all;
  const counts = sum(rows);
  const stats: [string, number][] = [[method.unit, counts.total]];
  if (source === 'calls') stats.push(['answered calls', counts.answered], ['recordings', counts.recorded],
    ['AI-rated calls', counts.ratedCalls], ['rated recordings', counts.base]);
  if (source === 'teaching') stats.push(['AI-analysed sessions', counts.positive], ['sessions with recordings', counts.recorded]);
  if (kind) stats.push(['rated criteria', counts.base]);
  if (source === 'feedback') stats.push(['positive responses', counts.positive], ['form types', forms(rows).length]);
  return <section className={s.breakdown}>
    {kind && <h2>{method.title}</h2>}
    {source === 'feedback' && <label className={s.field}>Form type
      <select value={form || ''} onChange={e => {
        const next = new URLSearchParams(params);
        if (e.target.value) next.set('form', e.target.value); else next.delete('form');
        setParams(next);
      }}><option value="">All form types</option>
        {forms(data.buckets).map(f => <option key={f.group} value={f.group}>{formTitle(f.group)}</option>)}
      </select>
    </label>}
    <p>{period} · {method.dates} (UK)</p>
    {!rows.length ? <p className={s.panel}>No eligible {method.unit} in this selection.</p> : <>
      <div className={s.statGrid}>{stats.map(([label, count]) =>
        <div className={s.card} key={label}><strong>{number(count)}</strong><h3>{label}</h3></div>)}
      </div>
      {source === 'feedback' && !trend ? <div className={s.two}>
        {forms(rows).map(f => <Result key={f.group} title={formTitle(f.group)}
          rows={rows.filter(r => r.group === f.group)} {...{ data, source, period }}/>)}
      </div> : <>
        <Result {...{ rows, source, data, period }} title={method.measure}/>
        <Trend rows={rows} title={method.measure}/>
      </>}
      <details className={s.panel}>
        <summary>Method &amp; sources</summary>
        <p>{method.definition}</p>
        <p>{method.source} · {coverage(rows)} · Data checked {checked(data.asOf)}</p>
      </details>
    </>}
    {source === 'teaching' && <p>Human teaching reviews are not linked. No sign-off count is available.</p>}
  </section>;
}

export function Details({ page, results }: {page: Exclude<Page, 'overview'>; results: Results}) {
  const [params] = useSearchParams();
  const kind = params.get('tab') === 'mcm' ? 'MCM' : 'PR';
  const tabs = page === 'feedback' ? [['breakdown','Response breakdown'], ['trends','Monthly trends']]
    : page === 'sessions' ? [['pr','Progress reviews'], ['mcm','Monthly coaching meetings']] : [];
  const selected = tabs.some(([key]) => key === params.get('tab')) ? params.get('tab') : tabs[0]?.[0];
  const [heading, description] = {
    sessions: ['Coaching and reviews', 'AI reports and historical human IQA use separate samples and assessment criteria.'],
    teaching: ['Live teaching', 'Recorded teaching time establishes which sessions were held.'],
    feedback: ['Respondent feedback', 'Positive classifications across completed LMS forms. Each form type has its own sample.'],
    calls: ['Call quality', 'A single call can have several recordings. Ratings apply to individual recordings.'],
    emails: ['Emails', 'Reply timing measures responsiveness. It cannot establish the quality of a reply.'],
  }[page];
  return <>
    <div className={s.heading}>
      <div className={s.eyebrow}>Kent Business College · Quality &amp; Impact</div>
      <h1>{heading}</h1><p>{description}</p>
    </div>
    {!!tabs.length && <nav className={s.tabs} aria-label={heading}>
      {tabs.map(([key, label]) => <Link key={key} aria-current={selected === key ? 'page' : undefined}
        to={impactLink(params, page, key, params.get('form'))}>{label}</Link>)}
    </nav>}
    {page === 'emails' ? <div className={s.panel}><h2>Reply timing</h2>
      <p>Verified reply times are not connected to Quality Hub. No estimate is available for this period.</p></div>
    : page === 'sessions' ? <>
      <Breakdown results={results} source="sessions" kind={kind}/>
      <Breakdown results={results} source="history" kind={kind}/>
    </> : <Breakdown results={results} source={page}/>}
  </>;
}
