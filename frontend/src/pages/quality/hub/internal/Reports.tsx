import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { type LucideIcon, ArrowRight, CalendarCheck, ClipboardCheck, Clock, GraduationCap, Headphones, ListChecks, Mail, MessagesSquare, MessageSquareText, PhoneCall, ShieldAlert, Sparkles, UserCheck } from 'lucide-react';
import { count, typeLabel, dates, dateLabel, groupDates, num, pct, type Row, type Page } from './data';
import { Bar, Chart, Figures, Panel, Stat, Table } from './Widgets';
import hub from '../QualityHub.module.css';
import s from './Internal.module.css';

export type LinkTo=(page:Page, kind?:string)=>string;
const share=(rows:Row[],base='total')=>pct(count(rows,'red'),count(rows,base));
const ratio=(rows:Row[],base='total',key='red')=>num(count(rows,key))+' of '+num(count(rows,base));
const months=(rows:Row[])=>[...groupDates(rows)].sort(([a],[b])=>b.localeCompare(a));
const titles={PR:'Progress reviews',MCM:'Monthly coaching',Feedback:'Feedback'};
const byType=(rows:Row[])=>Array.from(new Set(rows.map(r=>r.group))).map(key=>({
  name:typeLabel(key),rows:rows.filter(r=>r.group===key),
})).sort((a,b)=>count(b.rows,'red')-count(a.rows,'red'));

function Negative({rows,link}:{rows:Row[];link?:string}) {
  const groups=byType(rows).filter(group=>count(group.rows,'red'));
  return <Panel title="Where negative feedback sits" note="By feedback type, out of that type’s completed responses"
    action={link&&<Link to={link}>Open <ArrowRight size={16}/></Link>}>
    {groups.length?groups.map(group=><Bar key={group.name} label={group.name} n={count(group.rows,'red')} total={count(group.rows)}/>)
      :<p>{rows.length?'No negative responses.':'No responses in this period.'}</p>}
  </Panel>;
}

function OverviewRow({icon:Icon, name, value, badge, caption, to, children}:{
  icon:LucideIcon; name:string; value:string; badge:string; caption:string; to:string; children:ReactNode;
}) {
  return <article className={hub.managerPriority}>
    <span className={hub.managerPriorityIcon}><Icon size={20} aria-hidden="true"/></span>
    <div className={hub.managerPriorityBody}>
      <div className={hub.managerPriorityTitle}><h3>{name}</h3><span>{badge}</span></div>
      <div className={hub.managerPriorityValue} data-tone={parseFloat(value)>0?'red':'neutral'}>
        <strong>{value}</strong><span>{caption}</span>
      </div>
      <div className={hub.managerPriorityNote}>{children}</div>
    </div>
    <Link className={hub.managerOpen} to={to}>View evidence <ArrowRight size={16} aria-hidden="true"/></Link>
  </article>;
}

type Reports = {sessions:Row[];history:Row[];teaching:Row[];calls:Row[];feedback:Row[]};
export function Overview({rows,link,issues}:{rows:Reports;link:LinkTo;issues:Partial<Record<keyof Reports,string>>}) {
  const [series,setSeries]=useState<keyof typeof titles>('Feedback');
  const {feedback,calls,teaching,sessions,history}=rows;
  const weekly=series==='Feedback';
  const selected=weekly?feedback:sessions.filter(r=>r.group===series);
  const chartIssue=weekly?issues.feedback:issues.sessions;
  return <div className={s.overview}>
    <div className={hub.managerPriorityCard}>
      {(['PR','MCM'] as const).map(kind=>{
        const reports=sessions.filter(r=>r.group===kind), human=history.filter(r=>r.group===kind);
        return <OverviewRow key={kind} icon={kind==='PR'?ClipboardCheck:MessagesSquare} name={titles[kind]} value={share(reports)}
          to={link('sessions',kind)} badge="AI rating" caption="Completed AI reports rated red overall">
          <div>{issues.sessions||ratio(reports)+' · '+dates(reports,true)}</div>
          <div>Human IQA · {issues.history||ratio(human)+' ('+share(human)+')'}</div>
        </OverviewRow>;
      })}
      <OverviewRow icon={GraduationCap} name="Live teaching" value="—" badge="Coverage" to={link('teaching')} caption="No overall lesson rating">
        {issues.teaching||<><div>{count(teaching,'red')+count(teaching,'amber')} of {count(teaching,'base')} AI teaching criteria rated red or amber · {dates(teaching)}</div>
        <div>{ratio(teaching,'total','analysed')} held sessions analysed</div></>}
      </OverviewRow>
      <OverviewRow icon={Headphones} name="Call quality" value={share(calls,'base')} badge="AI rating" to={link('calls')} caption="Rated recordings the AI rated bad">
        <div>{issues.calls||ratio(calls,'base')+' · '+dates(calls,true)}</div>
      </OverviewRow>
      <OverviewRow icon={MessageSquareText} name="Feedback" value={share(feedback)} badge="Responses" to={link('feedback')} caption="Completed responses scoring below 50 out of 100">
        <div>{issues.feedback||ratio(feedback)+' · '+dates(feedback)}</div>
      </OverviewRow>
      <p className={hub.managerTotalsNote}>Each figure uses its own evidence base. AI ratings and human reviews are reported separately. Email reply quality is not assessed.</p>
    </div>
    <div className={s.insights}>
      <Panel title="Trend · lower is better" note={(weekly?'Completed responses scoring below 50 out of 100, by week':series+' reports rated red overall, by month')+' · '+(chartIssue||dates(selected,!weekly))}
        action={<div className={s.pills}>{(['Feedback','PR','MCM'] as const).map(key=><button key={key} aria-pressed={series===key} onClick={()=>setSeries(key)}>{key}</button>)}</div>}>
        {chartIssue?<p>{chartIssue}</p>:<Chart rows={selected} weekly={weekly}/>}
      </Panel>
      {issues.feedback?<Panel title="Where negative feedback sits"><p>{issues.feedback}</p></Panel>:<Negative rows={feedback} link={link('feedback')}/>}
    </div>
  </div>;
}

export function Reviews({ai,human,aiIssue,humanIssue}:{ai:Row[];human:Row[];aiIssue?:string;humanIssue?:string}) {
  const metrics=new Map<string,number>();
  for(const row of ai)for(const [name,n] of Object.entries(row.metrics))metrics.set(name,(metrics.get(name)??0)+n);
  const reports=groupDates(ai),reviews=groupDates(human);
  const keys=[...new Set([...reports.keys(),...reviews.keys()])].sort().reverse();
  const cells=(rows?:Row[])=>rows&&count(rows)?[count(rows),count(rows,'red'),share(rows)]:['—','—','—'];
  return <>
    <div className={s.three}>
      <Stat icon={Sparkles} name="AI reports" value={share(ai)} tone="red" tint="purple" badge="AI rating" caption="Completed AI reports rated red overall">
        {aiIssue||ratio(ai)+' completed AI reports · '+num(count(ai,'amber'))+' amber'}
      </Stat>
      <Stat icon={UserCheck} name="Human IQA reviews" value={share(human)} tone="red" tint="blue" badge="Reviewer rating" caption="Completed reviews with at least one red criterion">
        {humanIssue||ratio(human)+' completed reviews · '+num(count(human,'amber'))+' amber without red'}
      </Stat>
      <Stat icon={ListChecks} name="What was looked at" value={aiIssue?'—':count(ai)} badge="Volume" caption="Sessions with a completed AI report">
        {humanIssue||num(count(human))+' completed human reviews · '+count(human,'drafts')+' drafts excluded. Samples can differ.'}
      </Stat>
    </div>
    <div className={s.split}>
      <Panel title="AI reports by month · lower is better" note={aiIssue||'Share of completed AI reports rated red overall · '+dates(ai,true)}>
        {!aiIssue&&<Chart rows={ai}/>}
      </Panel>
      <Panel title="AI criteria most often red" note={aiIssue||'Out of '+num(count(ai))+' completed AI reports'}>
        {[...metrics].sort((a,b)=>b[1]-a[1]).slice(0,5).map(([label,n])=><Bar label={label} key={label} n={n} total={count(ai)}/>)}
        {!aiIssue&&!metrics.size&&<p>No red criteria recorded.</p>}
        <p>These are individual AI criterion ratings. The overall rating comes from the saved report.</p>
      </Panel>
    </div>
    <Panel title="Monthly figures" note="By session date, newest first. AI and human reviews have separate totals.">
      <Table heads={['Month','AI reports','AI red','Share','Human reviews','With a red criterion','Share']}
        rows={keys.map(k=>[dateLabel(k,true),...cells(reports.get(k)),...cells(reviews.get(k))])}/>
    </Panel>
  </>;
}

export function Teaching({rows,human,issue,humanIssue}:{rows:Row[];human:Row[];issue?:string;humanIssue?:string}) {
  const base=count(rows,'base'), alerts=count(rows,'red')+count(rows,'amber'), analysed=count(rows,'analysed');
  return <>
    {!issue&&<>
      <div className={s.three}>
        <Stat name="AI criteria red or amber" icon={GraduationCap} tint="blue" value={pct(alerts,base)} badge="Criteria" caption="Teaching criteria the AI rated red or amber, out of those it could assess">
          {alerts} of {base} assessed criteria from {analysed} analysed sessions
        </Stat>
        <Stat name="AI analysis coverage" icon={Sparkles} value={pct(analysed,count(rows))} badge="Coverage" caption="Held sessions with a completed teaching analysis">
          {analysed} analysed of {count(rows)} held sessions
        </Stat>
        <Stat name="Held sessions" icon={CalendarCheck} value={count(rows)} caption="Completed live sessions with a recorded start and end">{dates(rows)}</Stat>
      </div>
      <div className={s.split}>
        <Panel title="Sessions by month" note="By the UK date the session started, newest first">
          <Table heads={['Month','Held','Analysed by AI','Assessed criteria','Red or amber']} rows={months(rows).map(([d,r])=>
            [dateLabel(d,true),count(r),count(r,'analysed'),count(r,'base')||'—',count(r,'base')?count(r,'red')+count(r,'amber'):'—'])}/>
        </Panel>
        <Panel title="Criteria rated red or amber" note={'Out of '+base+' assessed criteria'}>
          <Bar label="Red" n={count(rows,'red')} total={base}/><Bar label="Amber" n={count(rows,'amber')} total={base} tone="gold"/>
        </Panel>
      </div>
      <p>AI analysis covers {analysed} of {count(rows)} held sessions. Percentages describe the assessed colour criteria only. No rating is inferred for other lessons.</p>
    </>}
    <Panel title="Human teaching reviews" note={humanIssue||'Completed reviewer forms for live teaching · '+dates(human,true)+' · separate from AI assessments'}>
      {!humanIssue&&<>
        <div className={s.three}>
          <Stat icon={UserCheck} name="Criteria rated red" tone="red" tint="blue" value={share(human,'base')} badge="Reviewer rating" caption="Criteria reviewers rated red">{ratio(human,'base')} rated criteria</Stat>
          <Stat icon={ShieldAlert} name="Criteria rated amber" tone="gold" value={pct(count(human,'amber'),count(human,'base'))} caption="Criteria reviewers rated amber">{ratio(human,'base','amber')} rated criteria</Stat>
          <Stat icon={CalendarCheck} name="Completed reviews" value={count(human)} badge="Volume" caption="Human teaching reviews marked completed">Unrated and non-applicable criteria are excluded.</Stat>
        </div>
        <Table heads={['Month','Completed reviews','Rated criteria','Red','Amber']} rows={months(human).map(([d,r])=>[dateLabel(d,true),count(r),count(r,'base'),count(r,'red'),count(r,'amber')])}/>
        <details><summary>What this counts</summary>Each completed form contributes its recorded green, gold, amber and red ratings. Completion alone does not confirm sign-off.</details>
      </>}
    </Panel>
  </>;
}

export function Calls({rows,actions,issue,actionIssue}:{rows:Row[];actions:Row[];issue?:string;actionIssue?:string}) {
  const n=(key:string)=>count(rows,key), answered=n('answered');
  return <>
    <div className={s.three}>
      <Stat icon={Headphones} name="Rated bad" value={share(rows,'base')} tone="red" tint="teal" badge="AI rating" caption="Rated recordings the AI rated bad">
        {issue||ratio(rows,'base')+' rated recordings of answered calls'}
      </Stat>
      <Stat icon={PhoneCall} name="Engagement calls" value={issue?'—':count(rows)} badge="Volume" caption="Zoom Phone calls matched to an Engagement employee">
        {issue||num(answered)+' answered · '+num(count(rows)-answered)+' not answered · '+dates(rows,true)}
      </Stat>
      <Stat icon={UserCheck} name="Human call reviews" value={actionIssue?'—':count(actions,'failed')} badge="All time" caption="Signed human reviews with a failed criterion, all time">
        {actionIssue||'Out of '+count(actions,'signed')+' signed human reviews'}
      </Stat>
    </div>
    {!issue&&<>
      <div className={s.two}>
        <Panel title="AI rating: bad" note={'Out of '+num(n('base'))+' rated recordings'}>
          <Bar label="Bad" n={n('red')} total={n('base')}/><p>The separate 1 to 5 score is never converted into a call rating.</p>
        </Panel>
        <Panel title="From calls to rated recordings" note="What the rating covers">
          <Figures items={[[ 'Engagement calls',count(rows)],['Answered',answered],['Recordings of matched calls',n('clips')],
            ['Analysed by AI',n('analysed')],['Given an AI rating on an answered call',n('base')],['Without an eligible rating or score',n('unrated')],
            ['Carrying only a 1 to 5 score',n('numeric')],['Awaiting analysis',n('waiting')],['Analysis did not complete',n('failed')]]}/>
        </Panel>
      </div>
      <Panel title="Calls by month" note="By the UK date the call started, newest first">
        <Table heads={['Month','Calls','Answered','Not answered']} rows={months(rows).map(([d,r])=>[dateLabel(d,true),count(r),count(r,'answered'),count(r)-count(r,'answered')])}/>
      </Panel>
      <p>The quality rate counts recordings with an AI rating. Unanswered calls never count as quality failures.</p>
    </>}
  </>;
}

export function Feedback({rows}:{rows:Row[]}) {
  const first=byType(rows)[0], n=first?count(first.rows,'red'):0;
  return <>
    <div className={s.three}>
      <Stat icon={MessageSquareText} name="Negative feedback" value={share(rows)} tone="red" tint="gold" caption="Responses scoring below 50 out of 100">{ratio(rows)} completed responses</Stat>
      <Stat icon={ShieldAlert} name="Most negative responses" value={n||'—'} caption={n?first.name:'No negative responses'}>{n?ratio(first.rows)+' responses of that type':dates(rows)}</Stat>
      <Stat icon={ListChecks} name="Responses" value={count(rows)} caption="Completed responses, each counted once">{dates(rows)}</Stat>
    </div>
    <div className={s.split}>
      <Panel title="Weekly negative feedback · lower is better" note={'Share of completed responses scoring below 50 · '+dates(rows)}>
        <Chart rows={rows} weekly/>
      </Panel>
      <Negative rows={rows}/>
    </div>
    <Panel title="Weekly figures" note="By the week each response was submitted, newest first">
      <Table heads={['Week starting','Completed responses','Negative','Negative share']}
        rows={[...groupDates(rows,true)].sort(([a],[b])=>b.localeCompare(a)).map(([d,r])=>[dateLabel(d),count(r),count(r,'red'),share(r)])}/>
    </Panel>
    <p>Every completed response counts towards the total. Unscored responses stay in the total. Written comments are not scored here.</p>
  </>;
}

export function Actions({rows,day,children}:{rows:Row[];day:string;children:ReactNode}) {
  const n=(key:string)=>count(rows,key);
  return <>
    <div className={s.four}>
      <Stat icon={ListChecks} name="Outstanding tickets" value={n('tickets')} tone="purple" badge="All time" caption="Tickets not yet resolved">Position on {dateLabel(day)}</Stat>
      <Stat icon={ShieldAlert} name="Overdue" value={n('ticketsLate')} caption="Outstanding tickets past their due date">{n('ticketsLate')} of {n('tickets')} outstanding · {n('urgent')} high priority and unassigned</Stat>
      <Stat icon={Clock} name="Due today" value={n('ticketsToday')} caption="Outstanding tickets due today">{n('ticketsUndated')} outstanding with no due date</Stat>
      <Stat icon={CalendarCheck} name="Action plans" value={n('plans')} tone="red" caption="Action plans still active">{n('plansLate')} overdue · {n('plansUndated')} with no due date</Stat>
    </div>
    <div className={s.two}>
      <Panel title="Outstanding tickets by stage" note={n('tickets')+' outstanding tickets'}>
        {[['Open, unassigned','open'],['Assigned','assigned'],['In progress','working'],['Awaiting verification','verification']].map(([label,key])=>
          <Bar key={key} label={label} n={n(key)} total={n('tickets')} tone="purple"/>)}
      </Panel>
      <Panel title="Unresolved internal findings" note="Raised by reviewers in this quality system">
        <Figures items={[[ 'Open',n('findings')-n('inProgress')],['In progress',n('inProgress')],['High severity, unresolved',n('high')]]}/>
        <p>Internal findings are tracked separately from respondent feedback.</p>
      </Panel>
    </div>
    <p>All time. Tickets with no due date are excluded from overdue counts. {children}</p>
  </>;
}

export function Emails() {
  return <div className={s.two}>{['Reply quality – Not assessed','Reply time – Unavailable'].map((title,i)=>
    <section className={s.panel} key={title}><div className={s.empty}><Mail size={22}/><h2>{title}</h2>
      <p>{i?'No verified email timing source is connected to this view.':'There is no quality score for staff replies. Response time alone cannot measure quality.'}</p>
    </div></section>)}</div>;
}
