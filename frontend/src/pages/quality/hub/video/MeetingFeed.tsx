import { useEffect, useState } from 'react';
import { CalendarDays, Check, ChevronLeft, ChevronRight, Clapperboard, FileText, GraduationCap,
  Library, Mic, RefreshCw, Search, Video } from 'lucide-react';
import { coachFetch } from '@/lib/coachFetch';
import s from './MeetingFeed.module.css';

type Source = 'coaching' | 'live';
export type MeetingRow = {
  id:string; source:Source; title:string; category:string; start:string; end:string;
  recording:boolean; transcript:boolean; captions:boolean; imported:number; library:string|null;
};
type ResponseData = {asOf:string; rows: MeetingRow[]};
const endpoint='/coach_api/qms/hub/meetings/feed/';
const names={coaching:'Coaching',live:'Live teaching'};
const size=10;
const dayLabel=new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'Europe/London'});
const hour=new Intl.DateTimeFormat('en-GB',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/London'});
const number=(value:number)=>value.toLocaleString('en-GB');
const hasText=(row:MeetingRow)=>row.transcript||row.captions;
const periodKeys=['from','to','period'] as const;
function currentDates() {
  const params=new URLSearchParams(window.location.search);
  let start=params.get('from')||'', end=params.get('to')||'';
  const period=params.get('period');
  if(!start && !end && ['year','month','quarter'].includes(period||'')){
    const now=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/London'}).format(new Date());
    const m=Number(now.slice(5,7));
    const first=period==='month'?m:period==='year'?1:1+3*Math.floor((m-1)/3);
    start=now.slice(0,5)+String(first).padStart(2,'0')+'-01';
    end=now;
  }
  return {start,end};
}

export function MeetingLink(){
  const source=new URLSearchParams(window.location.search);
  const params=new URLSearchParams({mode:'executive',focus:'highlights',page:'centre-video-library',meetings:'1'});
  for(const key of periodKeys) if(source.get(key)) params.set(key,source.get(key)!);
  return <a className={s.link} href={'?'+params}><CalendarDays size={16} aria-hidden="true"/>Meeting records<ChevronRight size={15} aria-hidden="true"/></a>;
}

function isRow(row: MeetingRow){
  return row && ['coaching','live'].includes(row.source) && /^[0-9a-f]{24}$/.test(row.id)
    && typeof row.title==='string' && typeof row.category==='string'
    && Date.parse(row.end)>Date.parse(row.start)
    && [row.recording,row.transcript,row.captions].every(v=>typeof v==='boolean')
    && Number.isInteger(row.imported) && row.imported>=0
    && row.library===(row.imported?(row.source==='coaching'?'822010':'798153'):null);
}
function Entry({row}:{row:MeetingRow}) {
  const live=row.source==='live';
  const origin=live?'Curriculum':'Coaches';
  const Icon=live?GraduationCap:Mic;
  const start=new Date(row.start);
  return <tr>
    <td><div className={s.label}><i data-live={live}><Icon size={18} aria-hidden="true"/></i>
      <div><b dir="auto">{row.title}</b><small>{row.category}</small></div></div></td>
    <td><time dateTime={row.start}>{dayLabel.format(start)}</time>
      <small>{hour.format(start)} – {hour.format(new Date(row.end))} UK</small></td>
    <td><div className={s.chips}>
      <span data-ready={row.recording}><Video size={13} aria-hidden="true"/>{row.recording?'Recorded':'No recording'}</span>
      <span data-ready={hasText(row)}><FileText size={13} aria-hidden="true"/>{row.transcript?'Transcript':row.captions?'Captions':'No text'}</span>
    </div></td>
    <td>{row.library?<><b className={s.verified}><Check size={14} aria-hidden="true"/>{origin}</b>
      <small>Library {row.library} · {row.imported} {row.imported===1?'video':'videos'}</small></>:
      <><b>LMS</b><small>No matched import</small></>}</td>
  </tr>;
}

export function MeetingFeed(){
  const [period,setPeriod]=useState(currentDates);
  const [term,setTerm]=useState('');
  const [kind,setKind]=useState('all');
  const [filter,setFilter]=useState('all');
  const [page,setPage]=useState(0);
  const [attempt,setAttempt]=useState(0);
  const [read,setRead]=useState<{key:string;data?:ResponseData;error?:string}>();
  const {start,end}=period;
  const invalid=Boolean(start && end && start>end);
  const key=JSON.stringify([start,end,attempt]);
  const current=read?.key===key?read:undefined;
  useEffect(()=>{
    if(invalid) return;
    const ctl=new AbortController();
    const q=new URLSearchParams();
    if(start) q.set('from',start);
    if(end) q.set('to',end);
    const timeout=window.setTimeout(()=>{
      ctl.abort();
      setRead({key,error:'The meeting source took too long. Please retry.'});
    },16000);
    async function load(){
      try {
        const response=await coachFetch(endpoint+(q.toString()?'?'+q:''),{method:'GET',cache:'no-store',signal:ctl.signal});
        if(ctl.signal.aborted) return;
        if(!response.ok){
          const error=[401,403].includes(response.status)?'Super admin access is required to view meeting records.':
            response.status===422?'Choose a shorter date range to see all meetings.':'Meeting records are unavailable. Please retry.';
          setRead({key,error});
          return;
        }
        const data:ResponseData=await response.json();
        if(!Number.isFinite(Date.parse(data.asOf)) || !Array.isArray(data.rows)
          || !data.rows.every(isRow) || new Set(data.rows.map(row=>row.id)).size!==data.rows.length)
          throw Error('invalid feed');
        if(!ctl.signal.aborted) setRead({key,data});
      } catch {
        if(!ctl.signal.aborted) setRead({key,error:'Meeting records are unavailable. Please retry.'});
      } finally { window.clearTimeout(timeout); }
    }
    void load();
    return ()=>{ctl.abort();window.clearTimeout(timeout);};
  },[start,end,key,invalid]);
  const rows=current?.data?.rows||[];
  const needle=term.trim().toLocaleLowerCase('en-GB');
  const matches=rows.filter(r=>(kind==='all'||r.source===kind)
    && [r.title,r.category,names[r.source],r.library,r.library?(r.source==='live'?'curriculum':'coaches'):'lms']
      .join(' ').toLocaleLowerCase('en-GB').includes(needle));
  const visible=matches.filter(r=>filter==='all'||(filter==='recorded'?r.recording:
    filter==='text'?hasText(r):filter==='imports'?r.imported>0:filter==='missing'?!r.recording:!hasText(r)));
  const pages=Math.max(1,Math.ceil(visible.length/size));
  const position=Math.min(pages-1,page);
  const stamp=current?.data?new Date(current.data.asOf):null;
  const changeDate=(name:'start'|'end',v:string)=>{setPeriod(old=>({...old,[name]:v}));setPage(0);};
  const reset=()=>{setTerm('');setKind('all');setPage(0);setFilter('all');setPeriod({start:'',end:''});};
  const refresh=()=>{setPage(0);setAttempt(a=>a+1);};
  const stats=[
    ['Meetings',matches.length,CalendarDays,'all'],['With recording',matches.filter(r=>r.recording).length,Clapperboard,'recorded'],
    ['With text',matches.filter(hasText).length,FileText,'text'],['Bunny source',matches.filter(r=>r.imported>0).length,Library,'imports'],
  ] as const;
  return <section className={s.meetings} aria-label="Meeting records">
    <div className={s.top}><div><h2>Meeting records</h2>
      <p>Recorded coaching evidence and completed live classes. Times are shown in UK time.</p></div>
      <button type="button" onClick={refresh} disabled={invalid||!current}><RefreshCw size={15}/>Refresh meetings</button></div>
    <div className={s.filters}>
      <label className={s.search}><Search size={17}/><input type="search" placeholder="Coach, subject or library" aria-label="Search meetings"
        value={term} onChange={e=>{setTerm(e.target.value);setPage(0);}}/></label>
      <select value={kind} onChange={e=>{setKind(e.target.value);setPage(0);}} aria-label="Meeting type">
        <option value="all">All meeting types</option><option value="coaching">Coaching</option><option value="live">Live teaching</option>
      </select>
      <label>From<input type="date" min="2000-01-01" max={end||'2100-12-31'} value={start} onChange={e=>changeDate('start',e.target.value)}/></label>
      <label>To<input type="date" min={start||'2000-01-01'} max="2100-12-31" value={end} onChange={e=>changeDate('end',e.target.value)}/></label>
      <button type="button" onClick={reset}>Reset</button>
    </div>
    {invalid?<p role="alert">Select an end date on or after the start date.</p>:
      !current?<p role="status" className={s.notice}>Loading meetings from the LMS…</p>:
      current.error?<div className={s.notice} role="alert">{current.error} <button type="button" onClick={refresh}>Retry</button></div>:<>
        <div className={s.stats}>
          {stats.map(([label,value,Icon,id])=><button key={id} type="button" aria-pressed={id===filter} onClick={()=>{setFilter(id);setPage(0);}}>
            <span><Icon size={16}/>{label}</span><strong>{number(value)}</strong></button>)}
        </div>
        <div className={s.meta}><strong aria-live="polite">{number(visible.length)} {visible.length===1?'meeting':'meetings'}</strong>
          <select value={filter} onChange={e=>{setFilter(e.target.value);setPage(0);}} aria-label="Evidence filter">
           <option value="all">All evidence</option><option value="recorded">With recording</option><option value="text">With text</option>
           <option value="imports">Bunny source</option><option value="missing">No recording</option><option value="noText">No text</option>
          </select>
          <span>Checked {dayLabel.format(stamp!)} · {hour.format(stamp!)} UK</span>
        </div>
        {visible.length?<div className={s.frame}><table aria-label="Meetings and evidence">
          <thead><tr><th>Meeting</th><th>When</th><th>Evidence</th><th>Recording source</th></tr></thead>
          <tbody>{visible.slice(position*size,(position+1)*size).map(row=><Entry key={row.id} row={row}/>)}</tbody>
        </table></div>:<p className={s.notice} role="status">{rows.length?'No meetings match these filters.':'No meetings found for this period.'}</p>}
        <div className={s.bottom}><p>One row per call or class. Text includes transcripts and saved captions. Source matches use existing imports and do not grant playback.</p>
          {pages>1 && <nav aria-label="Meeting pages">
            <button type="button" aria-label="Previous meetings" disabled={!position} onClick={()=>setPage(position-1)}><ChevronLeft size={16}/></button>
            <span>{position+1} / {pages}</span>
            <button type="button" aria-label="Next meetings" disabled={position===pages-1} onClick={()=>setPage(position+1)}><ChevronRight size={16}/></button>
          </nav>}</div>
      </>}
  </section>;
}
