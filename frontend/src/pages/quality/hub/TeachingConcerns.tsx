import { useState } from 'react';
import { Link } from 'react-router-dom';
import { CircleAlert, Info } from 'lucide-react';
import { useHubQuery } from './location';
import { dateLabel } from './previewData';
import { Breakdown, FindingNotice } from './TeachingOverview';
import { elapsed, type Finding, type Summary } from './teachingStats';
import s from './TeachingAnalysis.module.css';

const sources = { Observation: 'AI observation', Measured: 'Measured timing' };

function CriterionFindings({ group }: { group: Finding[] }) {
  const { href } = useHubQuery();
  const [expanded, setExpanded] = useState(false);
  const red = group.filter(({ item }) => item.rating === 'Red').length;
  return <article className={`${s.panel} ${s.concernPanel}`}>
    <div className={s.concernHeading}><span><CircleAlert size={20} aria-hidden /></span><div>
      <h2>{group[0].item.title}</h2>
      <p>{group.length} {group.length === 1 ? 'finding' : 'findings'} · Unified teaching checklist</p>
    </div></div>
    <Breakdown parts={[['Red', red, '#b8163b', true], ['Not Met', group.length - red, '#eda400']]} />
    {(expanded ? group : group.slice(0, 4)).map(({ row, item }) =>
      <div className={s.finding} key={row.id}>
        <span data-rating={item.rating}>{item.rating} · {sources[item.source]}</span>
        <div><b>{row.title}</b><div className={s.findingMeta}>{[dateLabel(row.date), row.tutor, row.programme, row.group].filter(Boolean).join(' · ')}</div>
          <p>{item.reason}{item.clips?.length ? ' · Transcript at ' + elapsed(item.clips[0].start) : ''}</p>
        </div>
        <Link className={s.action} to={href({ record: row.id, criterion: item.id })}>Open session</Link>
      </div>)}
    {group.length > 4 && <button className={s.more} onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
      {expanded ? 'Show fewer' : 'Show all ' + group.length + ' findings'}</button>}
  </article>;
}

export function TeachingConcerns({ summary }: { summary: Summary }) {
  const { params, update } = useHubQuery();
  const criterion = params.get('finding');
  const source = params.get('origin') || '';
  const selected = summary.groups.filter(group => !criterion || group[0].item.id === criterion);
  const groups = selected.map(group => group.filter(({ item }) => !source || item.source === source)).filter(group => group.length);
  return <>
    <div className={s.sectionTitle}><h2>Quality concerns</h2><p>Review the criteria that need attention, then open the original session evidence.</p></div>
    <div className={s.pills}>
      {Object.entries({ '': 'All findings', ...sources }).map(([id, label]) =>
        <button key={id} aria-pressed={source === id} onClick={() => update({ origin: id })}>
          {label} <b>{selected.flat().filter(({ item }) => !id || item.source === id).length}</b>
        </button>)}
      <select aria-label="Filter by criterion" value={criterion || ''} onChange={e => update({ finding: e.target.value })}>
        <option value="">All criteria</option>
        {summary.groups.map(([{ item }]) => <option key={item.id} value={item.id}>{item.title}</option>)}
      </select>
    </div>
    <div className={s.concernNotice}>
      <div><Info size={18} aria-hidden /><p>Only Red and Not Met ratings from verified unified reports are shown. Each finding identifies its source. Human IQA confirmation is unavailable.</p></div>
      <FindingNotice summary={summary} />
      {!groups.length && !!summary.groups.length && !summary.pending && <p role="status">No findings match these filters.</p>}
    </div>
    {groups.map(group => <CriterionFindings group={group} key={group[0].item.id} />)}
  </>;
}
