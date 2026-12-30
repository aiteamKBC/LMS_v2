import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Award, ClipboardCheck, Eye, GraduationCap, Headphones, LayoutDashboard, ListChecks, Mail, Menu, MessageSquareText, PanelLeftClose, PanelLeftOpen, RefreshCw, ShieldAlert, X } from 'lucide-react';
import { checked, impactLink } from '../impact/impactData';
import { teamReports } from '../location';
import { pages, reads, typeLabel, filterRows, periodParams, useInternal, type Page, type Source } from './data';
import { Actions, Calls, Emails, Feedback, Overview, Reviews, Teaching, type LinkTo } from './Reports';
import s from './Internal.module.css';

const nav={
  overview:['Overview',LayoutDashboard,'Quality overview'],
  sessions:['PR & MCM Reviews',ClipboardCheck,'PR & MCM reviews'],
  teaching:['Live Teaching',GraduationCap,'Live teaching'],
  calls:['Call Quality',Headphones,'Call quality'],
  emails:['Emails',Mail,'Emails'],
  feedback:['Feedback',MessageSquareText,'Feedback'],
  actions:['Actions',ListChecks,'Actions'],
} as const;
const names:Record<Source,string>={sessions:'Session reports',history:'Human IQA',teaching:'Live teaching',calls:'Calls',feedback:'LMS Feedback',actions:'Quality records'};
const evidence={
  sessions:'Saved AI reports with an overall rating and historical IQA forms are separate samples. Missed sessions are excluded from AI reports. Only completed reviews count towards the human rate.',
  teaching:'Held sessions have an actual start and end. The AI breakdown counts colour ratings from the latest completed assessment for each eligible session. Human ratings come from completed teaching forms.',
  calls:'The denominator is recordings of answered Engagement calls with an explicit Bad, Good or Excellent rating. Signed human reviews are shown across all dates.',
  feedback:'Each submitted response counts once. A score below 50 out of 100 counts as negative. The (T) filter controls which forms are included.',
};
export function Internal({userName,onLogout}:{userName:string;onLogout:()=>void}) {
  const [params,setParams]=useSearchParams();
  const page=pages.find(id=>id===params.get('page'))??'overview';
  const {data,busy,refresh}=useInternal(page);
  const [collapsed,setCollapsed]=useState(false);
  const [menu,setMenu]=useState(false);
  const dialog=useRef<HTMLDialogElement>(null);
  const [account,setAccount]=useState(false);
  const open=(profile:boolean)=>{setAccount(profile);dialog.current?.showModal();};
  useEffect(()=>{ setMenu(false);if(dialog.current?.open)dialog.current.close();window.scrollTo(0,0); },[page]);
  const link:LinkTo=(to,kind)=>{
    const next=new URLSearchParams({mode:'executive',page:to});
    for(const key of ['from','to','period','days']) if(params.get(key))next.set(key,params.get(key)!);
    if(kind)next.set('kind',kind);
    return '?'+next;
  };
  const kind=params.get('kind')==='MCM'?'MCM':'PR';
  const reports=new URLSearchParams(teamReports(kind));
  for(const key of ['from','to','period']) if(params.get(key))reports.set(key,params.get(key)!);
  const details={to:'?'+reports,state:{reportOrigin:params.toString()}};
  const days=params.get('days')||((params.get('from')||params.get('to')||(params.get('period')||'all')!=='all')?'custom':'0');
  const active=params.get('form')||'';
  const include=params.get('includeT')==='1';
  const feedback=data.feedback;
  const forms=feedback&&feedback!=='error'?[...new Set(feedback.rows.map(row=>row.group))]:[];
  const update=(key:string,value:string)=>{
    const next=new URLSearchParams(params);
    if(value)next.set(key,value);else next.delete(key);
    setParams(next);
  };
  const issue=(source:Source)=>!data[source]?'Loading…':data[source]==='error'?'Source unavailable':undefined;
  const sources=reads[page];
  const missing=sources.filter(k=>data[k]==='error');
  const rows=(source:Source,group?:string)=>filterRows(data,source,params,group);
  const stamp=(key:Source)=>{
    const value=data[key];
    return !value||value==='error'?issue(key):checked(value.asOf);
  };
  const description=evidence[page as keyof typeof evidence];
  const classic=page==='sessions'?link('sessions',kind)+'&classic=1&criteria=old':link(page==='emails'||page==='teaching'?'overview':page)+'&classic=1';
  return <div className={s.root} data-compact={collapsed} data-menu={menu} onKeyDown={e=>{if(e.key==='Escape')setMenu(false);}}>
    {menu&&<button aria-label="Close navigation" className={s.shade} onClick={()=>setMenu(false)}/>}
    <aside className={s.rail}>
      <div className={s.brand}><b>KBC</b><div><strong>Quality Management</strong><small>Kent Business College</small></div></div>
      <nav aria-label="Internal quality pages">{pages.map(id=>{
        const [label,Icon]=nav[id];
        return <Link key={id} aria-current={page===id?'page':undefined} aria-label={label} title={label} to={link(id)} onClick={()=>setMenu(false)}>
          <Icon size={19}/><span>{label}</span>
        </Link>;
      })}</nav>
      <button className={s.collapse} onClick={()=>setCollapsed(!collapsed)} aria-label={collapsed?'Expand sidebar':'Collapse sidebar'}>
        {collapsed?<PanelLeftOpen size={19}/>:<><PanelLeftClose size={19}/>Collapse</>}
      </button>
      <button className={s.account} aria-label="Account and workspaces" onClick={()=>open(true)}>
        <b>{userName.split(/\s+/).slice(0,2).map(part=>part[0]).join('').toUpperCase()}</b>
        <div><strong>{userName}</strong><small>Executive</small></div>
      </button>
    </aside>
    <header className={s.header}>
      <button className={s.mobile} aria-label="Show navigation" aria-expanded={menu} onClick={()=>setMenu(true)}><Menu size={22}/></button>
      <h1>{nav[page][2]}</h1>
      {page!=='actions'&&<div className={s.pills} aria-label="Report period">
        {days==='custom'&&<span>{[params.get('from'),params.get('to')].filter(Boolean).join(' – ')||params.get('period')}</span>}
        {[0,90,30,7].map(n=><button key={n} aria-pressed={days===String(n)} onClick={()=>setParams(periodParams(params,n))}>{n?n+' days':'All time'}</button>)}
      </div>}
      {page!=='emails'&&<button className={s.outline} onClick={refresh} disabled={busy}><RefreshCw size={16}/>{busy?'Refreshing…':'Refresh'}</button>}
      <div className={s.roles}><Link to="?mode=manager">Quality Manager</Link><Link to="?mode=team">Quality Team</Link></div>
    </header>
    <main id="internal" className={s.content}>
      <div className={s.between}>
        <div className={s.switcher}><span><ShieldAlert size={17}/>Internal Quality</span>
          <Link to={impactLink(params,'overview')}><Award size={17}/>Quality &amp; Impact</Link></div>
        <div className={s.hint}><p><b>Internal improvement view</b> · where results fall short</p>
          {description&&<button className={s.outline} onClick={()=>open(false)}>View evidence</button>}
          {page==='sessions'&&<Link className={s.outline} {...details} title={kind+' reports · Read-only'}>
            <Eye size={16} aria-hidden="true"/>View details
          </Link>}
        </div>
      </div>
      {missing.length>0&&<p role="alert" className={s.alert}>{missing.map(k=>names[k]).join(', ')} unavailable. Refresh to try again.</p>}
      {page==='overview'&&<>
        <div className={s.sources} role="status">{sources.map(key=><span key={key} data-ready={!issue(key)}><b>{names[key]}</b> {!issue(key)&&'checked '}{stamp(key)}</span>)}</div>
        <Overview rows={{sessions:rows('sessions'),history:rows('history'),feedback:rows('feedback'),calls:rows('calls'),teaching:rows('teaching')}}
          issues={Object.fromEntries(sources.map(key=>[key,issue(key)]))} link={link}/>
      </>}
      {page==='sessions'&&<>
        <nav className={s.tabs}><Link to={link('sessions','PR')} aria-current={kind==='PR'}>Progress reviews (PR)</Link>
          <Link to={link('sessions','MCM')} aria-current={kind==='MCM'}>Monthly coaching (MCM)</Link></nav>
        <Reviews ai={rows('sessions',kind)} human={rows('history',kind)} aiIssue={issue('sessions')} humanIssue={issue('history')}/>
      </>}
      {page==='teaching'&&<Teaching rows={rows('teaching')} human={rows('history','teaching')} issue={issue('teaching')} humanIssue={issue('history')}/>}
      {page==='calls'&&<Calls rows={rows('calls')} actions={rows('actions')} issue={issue('calls')} actionIssue={issue('actions')}/>}
      {page==='emails'&&<Emails/>}
      {page==='feedback'&&!issue('feedback')&&<>
        <div className={s.filters}><div className={s.pills}>
          {['',...forms.sort((a,b)=>typeLabel(a).localeCompare(typeLabel(b)))].map(key=>
            <button key={key} aria-pressed={key===active} onClick={()=>update('form',key)}>{typeLabel(key)||'All types'}</button>)}
        </div>
        <label><input type="checkbox" role="switch" checked={include} onChange={()=>update('includeT',include?'':'1')}/>Include (T) forms</label></div>
        <Feedback rows={rows('feedback',active)}/>
      </>}
      {page==='actions'&&data.actions&&data.actions!=='error'&&
        <Actions rows={rows('actions')} day={new Date(data.actions.asOf).toLocaleDateString('sv-SE',{timeZone:'Europe/London'})}><Link to={classic}>View records</Link></Actions>}
    </main>
    <dialog ref={dialog} className={s.dialog} aria-labelledby="internal-dialog">
      <div className={s.between}><h2 id="internal-dialog">{account?userName:nav[page][2]+' evidence'}</h2>
        <button aria-label="Close" onClick={()=>dialog.current?.close()}><X size={20}/></button></div>
      {account?<><Link to="/choose-workspace">Workspaces</Link><Link to="?mode=executive&page=coverage">IQA Coverage</Link>
        <Link to={classic}>Classic reports</Link><button className={s.outline} onClick={onLogout}>Sign out</button></>:<>
        <p>{description}</p>{sources.map(k=><p key={k}><b>{names[k]}</b> · {stamp(k)}</p>)}
        {page==='teaching'?<Link to="?mode=manager&page=teaching">Open teaching sessions</Link>:<Link to={classic}>Open detailed reports</Link>}
        {page==='sessions'&&<>
          <Link {...details}>Open {kind} reports in Quality Team · Read-only</Link>
          <Link to="?mode=executive&page=coverage">IQA Coverage</Link>
        </>}
      </>}
    </dialog>
  </div>;
}
