import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, Film, PlayCircle, RefreshCw, Search } from 'lucide-react';
import { Link } from 'react-router-dom';
import { coachFetch } from '@/lib/coachFetch';
import { PR_MCM_START_DAY } from '../liveData';
import { categories, clock, filters, reasons, type Category, type Passage } from './momentLabels';
import { StreamLibrary } from './StreamLibrary';
import s from './VideoEvidence.module.css';

const base = '/coach_api/qms/hub/video/';
const sections = {existing:'Existing Clips',live:'Live Teaching',sessions:'PR & MCM',
  testimonials:'Recorded Testimonials',processing:'Processing',review:'Review'};
type Tab = keyof typeof sections;
type Row = {kind:Tab|'library';key:string;title:string;date:string;state:string;progress:string;job?:string};
type Cue = {index:number;start:number;end:number;speaker:string;text:string};
type Part = {offset:number;duration:number};
type Detail = Row & {version:string;parts:Part[];cues:Cue[];story:string;canCut:boolean;canReview:boolean;
  positiveMoments?:{first:number;last:number;start:number;end:number;kind:string;local:boolean}[];
  attempt:string;suggestions:{start:number;end:number}[];audit:{event:string;reason:string;at:string}[]};
type List = {rows:Row[];total:number;states:string[]};
const label = (key:string) => key==='matched'?'Matched · media unverified':key==='needs_review'?'Pending review':
  key.replace(/_/g,' ').replace(/^./, c=>c.toUpperCase());
function link(action:string, params:Record<string,string>) {
  return base+action+'/?'+new URLSearchParams(params);
}
async function request<T>(url:string,body?:object):Promise<T> {
  const res = await coachFetch(url,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
  const data = await res.json().catch(()=>null);
  if(!res.ok || !data) throw Error(label(data?.error || 'Source unavailable'));
  return data;
}
function useRead<T>(url:string) {
  const [value,set] = useState<{url:string;data?:T;error?:string}>();
  useEffect(()=>{
    let current=true;
    request<T>(url).then(data=>{if(current)set({url,data})},e=>{if(current)set({url,error:e.message})});
    return ()=>{current=false};
  },[url]);
  return value?.url===url ? value : undefined;
}

type Counts = {kind:string;held:number;reports:number;paired:number;
  matched:number;unmatched:number;transcripts:number;matched_reports:number};
type Totals = {start:string;end:string;unlinked:number;pairs:number;groups:Counts[];
  learners:number;matchedLearners:number;autoClips?:boolean};
const day = (value:string)=>new Date(value+'T12:00:00Z').toLocaleDateString('en-GB',{day:'numeric',month:'short',year:'numeric'});
type Saved = {key:string;kind:string;learner:string;coach:string;planned:string|null;actual:string;
  rating:string;score:string;count:number};
type Report = Saved & {summary:string;judgement:string;strengths:string[];actions:string[];
  criteria:{name:string;rating:string;score:string;notes:string;result:string;evidence:string[];quoteKeys?:(string|null)[]}[]};

function SavedReports({rev}:{rev:number}) {
  const [selected,select]=useState('');
  const [active,play]=useState('');
  const [category,choose]=useState<Category | ''>('');
  const current=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(selected)current.current?.scrollIntoView?.({block:'start'});
  },[selected]);
  const [search,filter]=useState('');
  const [onlyMoments,restrict]=useState(false);
  const result=useRead<{rows:Saved[]}>(link('reports',{rev:String(rev)}));
  const counts=useRead<{counts:Record<string,number|null>;clips?:Record<string,Passage[]>}>(link('moment-counts',{rev:String(rev),clips:'1'}));
  const totals=counts?.data?.counts;
  const clips=counts?.data?.clips;
  const matches=result?.data?.rows.filter(r=>(totals?.[r.key]??0)>0).length;
  const rows=result?.data?.rows.filter(r=>(!onlyMoments || (totals?.[r.key]??0)>0) &&
    [r.kind,r.learner,r.coach,r.planned,r.actual].join(' ').toLowerCase().includes(search.trim().toLowerCase()));
  const verified=rows?.filter(r=>clips?.[r.key])??[];
  const open=(key:string)=>{play('');select(key)};
  return <section className={s.saved} aria-label="Saved New Era reports">
    <div className={s.dashTitle}><h3>Saved AI reports · New Criteria</h3>
      <input type="search" value={search} placeholder="Search learner, coach or type" aria-label="Search saved reports"
        onChange={e=>{filter(e.target.value);open('')}}/></div>
    {result?.data && <div className={s.dashTitle}>
      {totals ? <button type="button" aria-pressed={onlyMoments} onClick={()=>{restrict(!onlyMoments);open('')}}>
        {onlyMoments?'Show all reports':`With positive moments (${matches})`}</button> :
        <small>{counts?'Moment counts unavailable. Open a report to check.':'Checking positive moments…'}</small>}
    </div>}
    {!selected && clips && !!rows?.length && <section className={s.passages} aria-label="Positive moments across reports">
      <div className={s.dashTitle}><h4>Positive moments · PR &amp; MCM</h4>
        <small>{verified.length} of {rows.length} reports with verified transcripts</small></div>
      {verified.length ? <MomentList items={verified.flatMap(report=>clips[report.key].map(passage=>({report,passage})))}
        category={category} choose={choose} playback={{id:'',active,select:play}} open={open}/> :
        <p>No verified timed transcripts for this selection.</p>}
    </section>}
    {!result ? <p role="status">Loading saved reports…</p> : !rows ? <p role="alert">Could not load saved reports. Close and reopen to retry.</p> :
      !rows.length ? <p>No accessible reports match this selection.</p> :
      rows.map(r=><div key={r.key} ref={selected===r.key?current:null}>
        <div className={s.reportRow}>
          <div><b>{r.kind} · {r.learner}</b><p>Coach · {r.coach}</p></div>
          <div>{r.planned && 'Planned '+day(r.planned)}<p>Held {day(r.actual)}</p></div>
          <div>New Criteria<p>{r.count} criteria</p>
            {totals && <small>{totals[r.key]==null?'Transcript unverified':
              totals[r.key]===1?'1 positive moment':`${totals[r.key]} positive moments`}</small>}</div>
          <button type="button" aria-expanded={selected===r.key} onClick={()=>open(selected===r.key?'':r.key)}>
            {selected===r.key?'Close report':'Open report'}</button>
        </div>
        {selected===r.key && <OriginalReport id={r.key} rev={rev}/>}
      </div>)}
  </section>;
}

type Playback = {id:string;active:string;select:(position:string)=>void};
type Excerpt = {version:string;start:number;end:number;clipOnly?:boolean;saveOnPlay?:boolean};

function MomentPlayer({clip,url,retry}:{clip:Excerpt;url:string;retry:()=>void}) {
  const [src,setSrc]=useState('');
  const [savedLink,setSavedLink]=useState('');
  const [error,setError]=useState('');
  const [status,setStatus]=useState('Loading clip…');
  useEffect(()=>{
    const controller=new AbortController();
    let objectUrl='';
    async function load() {
      // A development StrictMode remount must not start a second encoder.
      await Promise.resolve();
      if(controller.signal.aborted)return;
      const response=await coachFetch(url,{signal:controller.signal,cache:'no-store',
        method:clip.saveOnPlay?'POST':'GET'});
      if(!response.ok) {
        const reason=(await response.json().catch(()=>null))?.error;
        if(response.status===403)throw Error('You do not have playback access to this recording.');
        if(reason==='range_unverified')throw Error('The source did not confirm partial access. The full recording will not be shown.');
        if(reason==='source_changed')throw Error('The source changed. Refresh the report before trying again.');
        if(reason==='clip_storage_unavailable' || reason==='integrity_failed')
          throw Error('Could not verify the private saved clip. Check storage access and retry.');
        throw Error('Could not prepare this clip. Check the recording and try again.');
      }
      if(response.headers.get('content-type')!=='video/mp4')throw Error('Unexpected clip format.');
      const saved=response.headers.get('X-Moment-Link') || '';
      if(clip.saveOnPlay && !saved.startsWith(base+'saved-moment/?'))throw Error('Saved clip link unavailable.');
      const blob=await response.blob();
      if(!controller.signal.aborted) {
        objectUrl=URL.createObjectURL(blob);
        if(clip.saveOnPlay)setSavedLink(saved);
        setSrc(objectUrl);
      }
    }
    load().catch(e=>{if(!controller.signal.aborted)setError(e.message)});
    return ()=>{controller.abort();if(objectUrl)URL.revokeObjectURL(objectUrl)};
  },[url,clip.saveOnPlay]);
  if(error)return <div role="alert">{error} <button type="button" onClick={retry}>Retry clip</button></div>;
  if(!src)return <p role="status">Preparing the selected clip…</p>;
  return <div className={s.preview}>
    <video src={src} controls playsInline controlsList="nodownload" aria-label="Positive moment clip"
      onLoadedMetadata={event=>{
        const player=event.currentTarget;
        if(!Number.isFinite(player.duration) || Math.abs(player.duration*1000-(clip.end-clip.start))>250){
          player.removeAttribute('src');
          setError('Clip duration does not match the timed quote.');
          return;
        }
        void player.play().catch(()=>setStatus('Press play to start the clip.'));
      }}
      onPlaying={()=>setStatus('Playing clip')} onPause={()=>setStatus('Paused')}
      onEnded={()=>setStatus('Clip complete')} onError={()=>setError('Could not play this clip.')}/>
    <small>Original timing · {clock(clip.start)} – {clock(clip.end)}</small>
    <small role="status">{status}</small>
    {savedLink ? <a href={savedLink} target="_blank" rel="noreferrer">Open saved clip · private link</a> :
      <small>Temporary private preview · saving is off</small>}
  </div>;
}

function QuotePlayer({id,quoteKey}:{id:string;quoteKey:string}) {
  const [attempt,retry]=useState(0);
  const [problem,fail]=useState('');
  const [status,setStatus]=useState('Loading recording…');
  const params={key:id,quote:quoteKey};
  const result=useRead<Excerpt>(link('excerpt',{...params,attempt:String(attempt)}));
  const clip=result?.data;
  const message:Record<string,string>={
    'Development store disabled':'Quote playback is disabled on this server. Ask the administrator to enable private previews.',
    Inaccessible:'You do not have playback access to this recording.',
    'Quote unmatched':'This quote could not be located uniquely in the timed transcript.',
    'Recording unverified':'The recording could not be matched to this transcript.',
    'Invalid timing':'The transcript and recording times could not be aligned.',
    Missing:'This recording or report is no longer available.',
  };
  if(!result)return <p role="status">Checking recording and playback access…</p>;
  if(!clip || problem)return <div role="alert">{problem || message[result.error||''] || 'Unable to verify this recording.'}
    {(problem || !message[result.error||'']) && <button type="button" onClick={()=>{fail('');setStatus('Loading recording…');retry(n=>n+1)}}>Retry playback</button>}</div>;
  if(clip.clipOnly)return <MomentPlayer key={clip.version} clip={clip} retry={()=>retry(n=>n+1)}
    url={link(clip.saveOnPlay?'save-moment':'excerpt-media',{...params,version:clip.version})}/>;
  const start=clip.start/1000,end=clip.end/1000;
  return <div className={s.preview}>
    <video controls playsInline preload="metadata" aria-label="Quote preview"
      src={link('excerpt-media',{...params,version:clip.version})+'#t='+start+','+end}
      onLoadedMetadata={event=>{
        const player=event.currentTarget;
        if(!Number.isFinite(player.duration) || player.duration<end){fail(message['Invalid timing']);return}
        player.currentTime=start;
        void player.play().catch(()=>setStatus('Press play to start the quote.'));
      }}
      onWaiting={()=>setStatus('Buffering recording…')}
      onPlaying={()=>setStatus('Playing quote')}
      onPause={event=>setStatus(Math.round(event.currentTarget.currentTime*1000)>=clip.end?'Quote complete':'Paused')}
      onPlay={event=>{
        const player=event.currentTarget;
        if(player.currentTime<start || Math.round(player.currentTime*1000)>=clip.end)player.currentTime=start;
      }}
      onTimeUpdate={event=>{
        const player=event.currentTarget;
        const position=Math.round(player.currentTime*1000);
        if(position>=clip.end){
          if(!player.paused)player.pause();
          if(position>clip.end)player.currentTime=end;
          setStatus('Quote complete');
        }
      }}
      onError={()=>fail('The recording could not be loaded. Check access and retry.')}/>
    <small>Recording · {clock(clip.start)} – {clock(clip.end)}</small>
    <small role="status">{status}</small>
  </div>;
}

function Quote({playback,position,quoteKey,line}:{playback:Playback;position:string;quoteKey?:string|null;line:string}) {
  if(!quoteKey)return <blockquote>{line}</blockquote>;
  const open=playback.active===position;
  return <div className={s.quote}>
    <button type="button" aria-expanded={open} onClick={()=>playback.select(open?'':position)}>
      <span>{line}</span><b><PlayCircle size={16}/>{open?'Close video':'Play quote'}</b>
    </button>
    {open && <QuotePlayer key={quoteKey} id={playback.id} quoteKey={quoteKey}/>}
  </div>;
}
type PassageResult = {key:string;state:string;items:Passage[]};

function MomentList({items,playback,category,choose,open}:{
  items:{passage:Passage;report?:Saved}[];playback:Playback;category:Category|'';
  choose:(value:Category|'')=>void;open?:(key:string)=>void;
}) {
  const matching=(tag:Category|'')=>tag?items.filter(({passage})=>passage.categories?.includes(tag)):items;
  const visible=matching(category);
  return <>
    <div className={s.clipFilters} role="group" aria-label="Filter positive moments">
      {filters.map(tag=><button type="button" key={tag} aria-pressed={category===tag}
        onClick={()=>{if(category!==tag){playback.select('');choose(tag)}}}>
        {tag?categories[tag]:'All clips'} <span>{matching(tag).length}</span>
      </button>)}
    </div>
    <p>Transcript suggestions for review. A moment can appear in several categories. Clips are private.</p>
    {!visible.length && <p role="status">No matching moments found in the verified text.</p>}
    {visible.map(({passage:m,report})=>{
      const id=report?.key??playback.id;
      const position='moment-'+id+'-'+m.quoteKey;
      return <div className={s.passage} key={position}>
        {report && open && <div className={s.dashTitle}>
          <b>{report.kind} · {report.learner} · {day(report.actual)}</b>
          <button type="button" onClick={()=>open(id)}>Open original report</button>
        </div>}
        <div className={s.dashTitle}><b>{reasons[m.kind]}</b><span>{clock(m.start)} – {clock(m.end)}</span></div>
        <Quote playback={{...playback,id}} position={position} quoteKey={m.quoteKey} line={m.quote}/>
        <div className={s.dashTitle}><small>{m.speaker}</small><span>{m.categories?.map(tag=>categories[tag]).join(' · ')}</span></div>
      </div>;
    })}
  </>;
}

function PositiveMoments({playback,rev}:{playback:Playback;rev:number}) {
  const id=playback.id;
  const [category,choose]=useState<Category | ''>('');
  const [attempt,retry]=useState(0);
  const result=useRead<PassageResult>(link('moments',{key:id,rev:String(rev),attempt:String(attempt)}));
  const data=result?.data;
  return <section className={s.passages} aria-label="Positive moments">
    <div className={s.dashTitle}><h4>Positive moments{data?.state==='ready' && data.key===id && ` (${data.items.length})`}</h4>
      <small>Transcript · Suggestions for review</small></div>
    {!result ? <p role="status">Checking timed transcript…</p> : !data || data.key!==id ?
      <div role="alert">Could not load moments. <button onClick={()=>retry(n=>n+1)}>Retry</button></div> :
      data.state!=='ready' ? <p>A single timed transcript could not be verified for this session.</p> :
      <MomentList items={data.items.map(passage=>({passage}))} category={category} choose={choose} playback={playback}/>}
  </section>;
}

function OriginalReport({id,rev}:{id:string;rev:number}) {
  const [active,select]=useState('');
  const playback={id,active,select};
  const result=useRead<Report>(link('report',{key:id,rev:String(rev)}));
  const report=result?.data;
  if(!result)return <p role="status">Opening saved report…</p>;
  if(!report || report.key!==id)return <p role="alert">This report is no longer available. Refresh the list.</p>;
  return <section className={s.original} aria-label="Original AI assessment">
    <h3>New Criteria · Read only</h3>
    <PositiveMoments playback={playback} rev={rev}/>
    {report.summary && <p>{report.summary}</p>}
    {report.judgement && <p>{report.judgement}</p>}
    {report.criteria.map((c,i)=><article key={i}>
      <div className={s.dashTitle}><b>{i+1}. {c.name}</b><strong>{c.rating || 'Unrated'} {c.score && '· '+c.score+' / 5'}</strong></div>
      {c.result && <p>{c.result}</p>}{c.notes && <p>{c.notes}</p>}
      {c.evidence.map((line,j)=><Quote key={j} playback={playback} position={i+'-'+j} quoteKey={c.quoteKeys?.[j]} line={line}/>)}
    </article>)}
    {!!report.strengths.length && <><h4>Strengths</h4>{report.strengths.map((x,i)=><p key={i}>{x}</p>)}</>}
    {!!report.actions.length && <><h4>Priority actions</h4>{report.actions.map((x,i)=><p key={i}>{x}</p>)}</>}
  </section>;
}

export function NewEraOverview({rev=0,href}:{rev?:number;href?:string}) {
  const [showReports,toggle]=useState(false);
  const result=useRead<Totals>(link('overview',{rev:String(rev)}));
  const d=result?.data;
  const [watch,setWatch]=useState<{source:Totals;ok:boolean}>();
  useEffect(()=>{
    if(!d?.autoClips)return;
    let current=true;
    request<{watching:boolean}>(link('watch-moments',{}),{}).then(
      value=>{if(current)setWatch({source:d,ok:value.watching})},
      ()=>{if(current)setWatch({source:d,ok:false})});
    return ()=>{current=false};
  },[d]);
  const count=d?.groups?.reduce((n,g)=>n+(g.matched_reports??0),0);
  return <section className={s.dashboard} aria-label="New Era session summary">
    <div className={s.dashTitle}><div><small>New Era · Video Evidence</small><h2>Progress reviews &amp; monthly coaching</h2></div>
      {href && <Link to={href}>Open video evidence →</Link>}</div>
    {!result ? <p role="status">Loading New Era…</p> : !d?.groups ? <p role="alert">New Era totals unavailable. Refresh to try again.</p> : <>
      <p>{day(d.start)} to {day(d.end)} · UK meeting start · New Criteria only</p>
      {d.autoClips && watch?.source===d && (watch.ok ?
        <small>Positive moments are prepared automatically after analysis while signed in.</small> :
        <small role="alert">Automatic clip preparation could not start. Refresh to retry.</small>)}
      {d.matchedLearners != null && <p><b>{d.groups.reduce((n,g)=>n+g.matched,0)} matches for {d.matchedLearners} learners</b> across {d.groups.reduce((n,g)=>n+g.held,0)} held sessions for {d.learners} learners.</p>}
      <div className={s.stats}>
        {d.groups.map(g=><article key={g.kind}>
          <h3>{g.kind==='progress_review'?'Progress reviews (PR)':'Monthly coaching (MCM)'}</h3>
          <div><strong>{g.held}</strong> held</div>
          {g.matched != null && <>
            <p><b>{g.matched} matched</b> · {g.unmatched} unmatched
              {g.held>g.matched+g.unmatched && <> · {g.held-g.matched-g.unmatched} other</>}</p>
            <p>Matched sessions · {g.transcripts} transcript{g.transcripts!==1?'s':''} · {g.matched_reports} completed AI report{g.matched_reports!==1?'s':''}</p>
          </>}
          <p>Held in this period · {g.paired} transcript and recording {g.paired===1?'match':'matches'}</p>
        </article>)}
        <article><h3>Meetings without a PR or MCM link</h3>
          <div><strong>{d.unlinked}</strong> with attendance reports</div>
          <p>{d.pairs} with a matching transcript and recording reference.</p>
          <p>Excluded from session totals and clipping until linked.</p>
        </article>
      </div>
      {count===0 && <p>No completed New Criteria reports for sessions held in this period.</p>}
      {!!count && <div className={s.dashTitle}>
        <button type="button" className={s.reportToggle} aria-expanded={showReports} onClick={()=>toggle(!showReports)}>
          {showReports?'Hide saved reports':`View saved reports (${count})`}</button>
        <small>By actual UK meeting date · New Criteria only</small>
      </div>}
      {!!count && showReports && <SavedReports key={rev} rev={rev}/>}
    </>}
  </section>;
}

export function VideoEvidence({entry}:{entry:string}) {
  const archive = <EvidenceWorkspace entry={entry}/>;
  return entry === 'video-library' ? <StreamLibrary archive={archive}/> : archive;
}

function EvidenceWorkspace({entry}:{entry:string}) {
  const [tab,change] = useState<Tab>(entry==='testimonials'?'testimonials':entry==='video-library'?'existing':'sessions');
  const [archive,archived] = useState(entry==='video-library');
  const [q,search] = useState('');
  const [state,filter] = useState('');
  const [page,go] = useState(1);
  const [row,open] = useState<Row>();
  const [rev,reload] = useState(0);
  const kind = tab==='existing' && archive?'library':tab;
  const [term,commit] = useState('');
  useEffect(()=>{
    const timer = window.setTimeout(()=>commit(q),250);
    return ()=>window.clearTimeout(timer);
  },[q]);
  const result = useRead<List>(link('list',{kind,q:term,state,page:String(page),rev:String(rev)}));
  const data = result?.data;
  function switchTo(t:Tab) {
    change(t); search('');commit('');filter('');go(1);open(undefined);reload(n=>n+1);
  }
  return <section className={s.workspace}>
    <div className={s.top}><div><small>Evidence Centre · Private workspace</small><h2>Video Evidence</h2>
      <p>From {tab==='sessions' ? day(PR_MCM_START_DAY) : '23 December 2026'} · UK dates</p></div>
      <button onClick={()=>{open(undefined);reload(n=>n+1)}}><RefreshCw size={15}/>Refresh</button></div>
    <nav aria-label="Video evidence">{(Object.keys(sections) as Tab[]).map(t=>
      <button key={t} aria-pressed={tab===t} onClick={()=>switchTo(t)}>{sections[t]}</button>)}</nav>
    {!row && tab==='sessions' && <NewEraOverview rev={rev}/>}
    {row ? <Editor row={row} back={()=>open(undefined)} done={switchTo}/> : <>
      <div className={s.tools}>
        <label><Search size={16}/><input type="search" aria-label="Search evidence" placeholder="Search evidence" value={q}
          onChange={e=>{search(e.target.value);go(1)}}/></label>
        {tab==='existing' && <select aria-label="Clip source" value={kind} onChange={e=>{archived(e.target.value==='library');switchTo(tab)}}>
          <option value="existing">Teaching clips</option><option value="library">Website library</option></select>}
        <select aria-label="Status" value={state} onChange={e=>{filter(e.target.value);go(1)}}>
          <option value="">All statuses</option>{(data?.states || (state?[state]:[])).map(x=><option key={x} value={x}>{label(x)}</option>)}</select>
      </div>
      <div className={s.panel}>
        {!result || q!==term ? <p role="status">Loading evidence…</p> : result.error ? <p role="alert">{
          result.error==='Development store disabled'?'The clip library and editing tools require the local video store.':
          result.error==='New era only'?'Only New Era is enabled in this workspace.':
          result.error+'. Check access or refresh.'}</p> :
        !data?.rows.length ? <p>No matching evidence in your permitted sources.</p> :
        data.rows.map(r=><div className={s.row} key={r.job||r.key}>
          <Film size={19}/><div><h3>{r.title}</h3><p>{r.kind==='library'?'Website library':sections[r.kind]} · {r.date} {r.progress}</p></div>
          <span>{label(r.state)}</span><button onClick={()=>open(r)}>Open</button></div>)}
      </div>
      {data && <div className={s.tools}><button disabled={page===1} onClick={()=>go(page-1)}>Previous</button>
        Page {page} · {data.total} results<button disabled={page*12>=data.total} onClick={()=>go(page+1)}>Next</button></div>}
    </>}
  </section>;
}

function Editor({row,back,done}:{row:Row;back:()=>void;done:(tab:Tab)=>void}) {
  const ids = {kind:row.kind,key:row.key,job:row.job||''};
  const result = useRead<Detail>(link('detail',ids));
  const d = result?.data;
  const video = useRef<HTMLVideoElement>(null);
  const stop = useRef(0);
  const [pos,time] = useState(0);
  const [part,select] = useState(0);
  const [first,start] = useState<number>();
  const [last,end] = useState<number>();
  const [shift,align] = useState(0);
  const [context,pad] = useState(30);
  const [query,find] = useState('');
  const [confirmed,confirm] = useState(false);
  const [reason,note] = useState('');
  const [busy,wait] = useState(false);
  const [error,fail] = useState('');
  const cues = d?.cues || [];
  const p = d?.parts[part];
  const a = (cues.find(c=>c.index===first)?.start ?? NaN)+shift;
  const b = (cues.find(c=>c.index===last)?.end ?? NaN)+shift;
  const playable = p && a>=p.offset && b<=p.offset+p.duration && b>a && b-a<=600000 &&
    first!==undefined && last!==undefined && last>=first && Math.abs(shift)<=60000 && context>=0 && context<=30;
  const left = Math.max(p?.offset||0,a-context*1000);
  const right = Math.min((p?.offset||0)+(p?.duration||0),b+context*1000);
  const stream = {...ids,version:d?.version||'',attempt:d?.attempt||'',part:String(part)};
  function seek(at:number,until=0) {
    const player=video.current;
    if(!player || !d)return;
    const i=d.parts.findIndex(x=>x.offset<=at && at<x.offset+x.duration);
    if(i<0){fail('Time outside verified recording.');return}
    const play=()=>{
      stop.current=until;
      player.currentTime=(at-d.parts[i].offset)/1000;
      void player.play().catch(()=>fail('Playback unavailable. Check access and try again.'));
    };
    if(i!==part){player.addEventListener('loadedmetadata',play,{once:true});select(i)}else play();
  }
  async function submit(action:string) {
    wait(true);fail('');
    try {
      await request(base+action+'/',{...stream,reason,confirmed,selection:{first,last,shift,context:Math.round(context*1000)}});
      done(action==='queue'||action==='render'?'processing':'review');
    } catch(e){fail((e as Error).message)}finally{wait(false)}
  }
  const change=()=>{confirm(false);stop.current=0;video.current?.pause()};
  return <>
    <div><button onClick={back}><ArrowLeft size={14}/>Back to list</button></div>
    {!result ? <p>Verifying recording and permissions…</p> : result.error ? <p role="alert">{result.error}</p> :
      d && <div className={s.editor}>
        <div className={s.panel}>
          <small>{d.kind==='library'?'Website library':sections[d.kind]} · {d.date} · {label(d.state)}</small>
          <h2>{d.title}</h2>
          {d.story && <p>{d.story}</p>}
          {p && <video controls preload="metadata" ref={video} src={link('media',stream)}
            onError={()=>fail('Media unavailable. Refresh to verify the source.')}
            onTimeUpdate={e=>{
              const player=e.currentTarget;
              const now=Math.round(player.currentTime*1000)+p.offset;
              time(now);
              if(stop.current && now>=stop.current){player.pause();player.currentTime=(stop.current-p.offset)/1000;stop.current=0}
            }}>
            {(d.job || cues.length>0) && <track key={part+'-'+shift} default kind="captions" label="English" srcLang="en"
              src={link('captions',{...stream,shift:String(shift)})}/>}
          </video>}
          {error && <p role="alert">{error}</p>}
          {d.canCut && <>
            <div className={s.tools}><label>Alignment (ms)<input type="number" min="-60000" max="60000" value={shift}
              onChange={e=>{change();align(Number(e.target.value))}}/></label>
            <label>Context each side (s)<input type="number" min="0" max="30" value={context}
              onChange={e=>{change();pad(Number(e.target.value))}}/></label></div>
            <p>{playable ? clock(left)+' – '+clock(right):'Choose start and end cues in one verified part, up to 10 minutes.'}</p>
            <label><input type="checkbox" checked={confirmed} disabled={!playable} onChange={e=>confirm(e.target.checked)}/> I confirm the recording, session and timing.</label>
            <div className={s.tools}><button disabled={!playable} onClick={()=>seek(left,right)}>Preview interval</button>
            <button className={s.primary} disabled={!confirmed||busy||!playable} onClick={()=>submit('queue')}>Queue clip</button></div>
          </>}
        </div>
        {d.job ? <div className={s.panel}><h3>Review history</h3>
          {d.audit.map((event,i)=><p key={i}>{event.at} · {label(event.event)} {event.reason}</p>)}
          {d.canReview && <><label>Reason<input value={reason} maxLength={1000} onChange={e=>note(e.target.value)}/></label>
          <div className={s.tools}>{(d.state==='needs_review'?['approve','reject']:['render']).map(action=>
            <button key={action} disabled={busy||!reason.trim()} onClick={()=>submit(action)}>{action==='render'?'Render again':label(action)}</button>)}</div></>}
          <p>Approval stays private. Each new render needs a fresh review.</p></div> :
          cues.length>0 && <div className={s.panel}>
            <details className={s.moments} open>
              <summary>Positive Moments ({d.positiveMoments?.length || 0})</summary>
              {!d.positiveMoments?.length && <p>No positive passages identified.</p>}
              {d.positiveMoments?.map(x=><button key={x.first+'-'+x.last} onClick={()=>{
                change();find('');start(x.first);end(x.last);seek(x.start+shift,x.end+shift)
              }}>
                <small>{label(x.kind)} · {x.local?'Phrase match':'AI suggestion'} · Pending review</small>
                <b>{clock(x.start)} – {clock(x.end)}</b>
                <span>{cues.filter(c=>c.index>=x.first && c.index<=x.last).map(c=>c.text).join(' ')}</span>
              </button>)}
            </details>
            <h3>Transcript</h3>
            <input type="search" placeholder="Search transcript" aria-label="Search transcript" value={query} onChange={e=>find(e.target.value)}/>
            {d.suggestions.length>0 && <details><summary>Suggested passages ({d.suggestions.length})</summary>
              {d.suggestions.map(x=><button key={x.start+'-'+x.end} onClick={()=>{
                const range=cues.filter(c=>c.start<x.end && c.end>x.start);
                change();start(range[0]?.index);end(range.at(-1)?.index);seek(x.start+shift)
              }}>{clock(x.start)} – {clock(x.end)}</button>)}</details>}
            <div className={s.transcript}>{cues.filter(c=>(c.speaker+' '+c.text).toLowerCase().includes(query.toLowerCase())).map(c=>
              <div key={c.index} aria-current={pos>=c.start+shift && pos<c.end+shift}>
                <button onClick={()=>seek(c.start+shift)}>{clock(c.start)} {c.speaker}</button>
                <p>{c.text}</p>{d.canCut && <><button aria-pressed={first===c.index} onClick={()=>{change();start(c.index);seek(c.start+shift)}}>Start</button>
                <button aria-pressed={last===c.index} onClick={()=>{change();end(c.index)}}>End</button></>}
              </div>)}</div>
          </div>}
      </div>}
  </>;
}
