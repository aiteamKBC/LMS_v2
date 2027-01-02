import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ArrowUpFromLine, Check, Clapperboard, Clock3, Copy, ExternalLink, Film, Link2, Search, LockKeyhole, Play, RefreshCw, X } from 'lucide-react';
import { coachFetch } from '@/lib/coachFetch';
import { MeetingFeed } from './MeetingFeed';
import s from './StreamLibrary.module.css';

const collections = {
  positive: 'Positive Moments', negative: 'Negative Moments', general: 'General Videos',
  live: 'Live sessions', coaching: 'Coaching Sessions',
};
type Group = keyof typeof collections;
const groups = Object.keys(collections) as Group[];
type Video = {
  id: string; category: Group; duration: number | null; offset: number | null;
  state: 'ready' | 'processing' | 'approved' | 'creating' | 'reserved' | 'failed' | 'review' | 'linked' | 'unavailable';
  library?: string; libraryId?: string; origin?: 'hub' | 'external'; videoId?: string;
  collectionName?: string | null; videoTitle?: string | null; sessionNumber?: number | null;
  collectionId?: string | null; checked?: string; playable?: boolean;
  session?: string | null; started: string | null; created: string | null; demo: boolean; checkable: boolean;
};
type Library = { mapReady?: boolean; videos: Video[]; player: boolean; upload: boolean; loginId: string };
type Operation = 'upload' | 'play' | 'check';
const captions = {
  linked: 'Linked', unavailable: 'Unavailable', approved: 'Approved', ready: 'Ready', processing: 'Processing', creating: 'Import pending',
  reserved: 'Reserved', failed: 'Failed', review: 'Review required',
};
const date = new Intl.DateTimeFormat('en-GB', {
  day:'numeric', month:'short', year:'numeric', hour:'2-digit', minute:'2-digit', timeZone:'Europe/London',
});
function clock(ms: number) {
  const seconds = Math.floor(ms / 1000);
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .slice(seconds >= 3600 ? 0 : 1).map(n => String(n).padStart(2, '0')).join(':');
}
function title(video: Video) {
  if (video.demo) return 'Stream test';
  if (video.origin === 'external' && video.videoTitle?.trim()) return video.videoTitle.trim();
  const label = video.session || (video.category === 'general' ? 'Video' : video.offset != null ? 'Clip' : 'Recording');
  return label + ' · ' + video.id.slice(0, 8);
}
function subjectKey(v: Video) {
  return v.origin === 'external' && v.libraryId === '798153' && v.category === 'live' && v.collectionName
    ? v.collectionId || v.collectionName : '';
}
function sessionLabel(v: Video) {
  return v.origin === 'external' && v.sessionNumber != null ? 'Session ' + v.sessionNumber : '';
}
function SourcePath({v}: {v: Video}) {
  const session = sessionLabel(v);
  if (v.origin !== 'external' || !(v.collectionName || session)) return null;
  return <div className={s.path}>
    {v.collectionName && <bdi>{v.collectionName}</bdi>}
    {session && <span>{session}</span>}
  </div>;
}
async function request<T>(action: 'list' | Operation, signal: AbortSignal, id?: string): Promise<T> {
  const response = await coachFetch('/coach_api/qms/hub/video/studio/' + action + '/', {
    method: 'POST', cache: 'no-store', signal, headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(id ? {id} : {}),
  });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

function SourceInfo({v}: {v: Video}) {
  const [copied, setCopied] = useState('');
  if (!v.libraryId || !/^[1-9][0-9]{0,14}$/.test(v.libraryId)) return null;
  const linked = v.origin === 'external';
  async function copy() {
    try {
      await navigator.clipboard.writeText(v.videoId!);
      setCopied('Copied');
    } catch { setCopied('Select the video ID to copy'); }
  }
  return <details className={s.source} data-linked={linked} onToggle={() => setCopied('')}>
    <summary><Link2 size={14}/><span>{linked ? 'Linked from ' : 'Stored in '}</span><strong>{v.library}</strong></summary>
    <dl>
      <dt>Library ID</dt><dd>{v.libraryId}</dd>
      {v.videoId && <><dt>Video ID</dt><dd>{v.videoId}</dd></>}
      {v.collectionId && <><dt>Collection ID</dt><dd>{v.collectionId}</dd></>}
      <dt>Quality Hub ID</dt><dd>{v.id}</dd>
      {v.checked && <><dt>Last checked</dt><dd>{date.format(new Date(v.checked))} UK</dd></>}
    </dl>
    <div className={s.sourceButtons}>
      {v.videoId && <button onClick={copy}><Copy size={13}/>Copy video ID</button>}
      <a href={'https://dash.bunny.net/stream/' + v.libraryId} target="_blank" rel="noopener noreferrer">
        Open library <ExternalLink size={13}/></a>
    </div>
    {copied && <small role="status">{copied}</small>}
  </details>;
}

export function StreamLibrary({archive}: {archive: ReactNode}) {
  const [location, setLocation] = useState('');
  const [subject, setSubject] = useState('');
  const [query, setQuery] = useState('');
  const [map, setMap] = useState(false);
  const [meetings, showMeetings] = useState(()=>new URLSearchParams(window.location.search).get('meetings')==='1');
  const [legacy, setLegacy] = useState(false);
  const [group, filter] = useState<'all' | Group>('all');
  const [library, setLibrary] = useState<Library>();
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState('');
  const [page, setPage] = useState(0);
  const [revision, reload] = useState(0);
  const [player, setPlayer] = useState<{title:string; url:string}>();
  const active = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (legacy || meetings) return;
    const ctl = new AbortController();
    active.current = ctl;
    setError(''); setLibrary(undefined); setPlayer(undefined); setBusy('list'); setConfirm('');
    request<Library>('list', ctl.signal).then(data => {
      if (ctl.signal.aborted) return;
      if (!Array.isArray(data.videos)) throw new Error('missing');
      setLibrary(data);
    }).catch(e => {
      if (!ctl.signal.aborted) setError(e.message === '403' ? 'Sign in with your authorised staff account.'
        : 'The private library is unavailable. Check your connection and try again.');
    }).finally(() => { if (!ctl.signal.aborted) setBusy(''); });
    return () => { ctl.abort(); active.current?.abort(); };
  }, [revision, legacy, meetings]);
  useEffect(() => { if (player) heading.current?.focus(); }, [player]);
  async function act(video: Video, op: Operation) {
    if (busy) return;
    const ctl = new AbortController();
    active.current = ctl;
    setBusy(video.id); setError(''); setConfirm(''); setPlayer(undefined);
    try {
      const result = await request<{url?:string}>(op, ctl.signal, video.id);
      if (ctl.signal.aborted) return;
      if (op === 'play') {
        const parsed = result.url?.match(/^https:\/\/player\.mediadelivery\.net\/embed\/([1-9][0-9]{0,14})\/([a-f0-9-]{36})\?token=[a-f0-9]{64}&expires=\d+$/);
        if (!parsed || parsed[1] !== (video.libraryId || '857938') || (video.videoId && parsed[2] !== video.videoId))
          throw new Error('invalid player');
        setPlayer({title: title(video), url: result.url});
      } else reload(n => n + 1);
    } catch {
      if (ctl.signal.aborted) return;
      setError(op === 'upload' && ['coaching','live'].includes(video.category)
        ? 'Link not confirmed. Check the source library, file hash and map settings. No session was uploaded.'
        : op === 'upload' ? 'Upload status is uncertain. Refresh the library before taking any further action.'
        : 'This video is unavailable. Refresh to check its status and your access.');
      setLibrary(undefined);
    } finally { if (!ctl.signal.aborted) setBusy(''); }
  }
  function tab(next:'hub'|'meetings'|'archive') {
    if (busy && busy !== 'list') return;
    setLegacy(next==='archive');
    showMeetings(next==='meetings');
    setPlayer(undefined);
    setConfirm('');
  }
  const all = library?.videos ?? [];
  const filtered = group === 'all' ? all : all.filter(v => v.category === group);
  const sources = [...new Map(all.filter(v => v.libraryId).map(v => [v.libraryId, v.library])).entries()];
  const located = filtered.filter(v => !location || (location === 'linked' ? v.origin === 'external' : v.libraryId === location));
  const subjects = [...new Map(located.filter(subjectKey).map(v => [subjectKey(v), v.collectionName!]))]
    .sort((a,b) => a[1].localeCompare(b[1]));
  const chosen = subjects.some(([key]) => key === subject) ? subject : '';
  const sessionQuery = query.match(/\bsession\s*#?\s*(\d+)\b/i);
  const terms = (sessionQuery ? query.replace(sessionQuery[0], ' ') : query).toLowerCase().split(/\s+/).filter(Boolean);
  const rows = located.filter(v => {
    if (chosen && subjectKey(v) !== chosen) return false;
    if (sessionQuery && v.sessionNumber !== Number(sessionQuery[1])) return false;
    if (!terms.length) return true;
    const text = [v.library, v.libraryId, v.videoId, v.collectionId, v.collectionName, v.id, title(v),
      sessionLabel(v), v.session, collections[v.category], v.started, v.created].join(' ').toLowerCase();
    return terms.every(word => text.includes(word));
  });
  if (chosen) rows.sort((a,b) => (a.sessionNumber ?? Number.MAX_SAFE_INTEGER) - (b.sessionNumber ?? Number.MAX_SAFE_INTEGER));
  const last = Math.max(0, Math.ceil(rows.length / 12) - 1);
  const current = Math.min(page, last);
  return <>
    <section className={s.shell} aria-label="Private video library">
      <div className={s.heading}>
        <div><small><LockKeyhole size={13}/> Quality Hub · Private</small><h1>Video library</h1></div>
        <div className={s.bar}>
          <button type="button" aria-pressed={!legacy&&!meetings} onClick={()=>tab('hub')}>Quality Hub</button>
          <button type="button" aria-pressed={meetings} onClick={()=>tab('meetings')}>Meetings</button>
          <button type="button" aria-pressed={legacy} onClick={()=>tab('archive')}>Existing clips</button>
        </div>
      </div>
      {meetings && <MeetingFeed/>}
      {!legacy && !meetings && <>
        <div className={s.sub}>
          <span>{library ? all.length + (all.length === 1 ? ' video' : ' videos') + ' · 5 collections' : 'Quality Hub Stream'}</span>
          <button type="button" disabled={!!busy} onClick={() => reload(n => n + 1)}><RefreshCw size={14}/> Refresh</button>
        </div>
        {library && <nav className={s.filters} aria-label="Collections">
          {(['all', ...groups] as const).map(k => <button type="button" key={k} aria-pressed={group === k}
            disabled={!!busy} onClick={() => {filter(k); setSubject(''); setPage(0); setPlayer(undefined); setConfirm('');}}>
            {k === 'all' ? 'All' : collections[k]}
            <span>{k === 'all' ? all.length : all.filter(v => v.category === k).length}</span>
          </button>)}
        </nav>}
        {library && <div className={s.locate}>
          <label><Search size={16}/><input aria-label="Search video sources" type="search" placeholder="Subject, title, library or video ID"
            value={query} onChange={e => {setQuery(e.target.value); setPage(0); setPlayer(undefined); setConfirm('');}}/></label>
          <select aria-label="Filter by library" value={location} onChange={e => {
            setLocation(e.target.value); setSubject(''); setPage(0); setPlayer(undefined); setConfirm('');
          }}>
            <option value="">All libraries</option>
            <option value="linked">Linked only</option>
            {sources.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
          {!!subjects.length && <select aria-label="Filter by subject" value={chosen} onChange={e => {
            setSubject(e.target.value); setPage(0); setPlayer(undefined); setConfirm('');
          }}>
            <option value="">All subjects</option>
            {subjects.map(([key,label]) => <option key={key} value={key}>
              {subjects.some(([k,name]) => k !== key && name === label) ? label + ' · ' + key.slice(0,8) : label}
            </option>)}
          </select>}
          <button aria-pressed={map} onClick={() => {setMap(!map);setPage(0);setConfirm('');}}>
            <Link2 size={15}/>{map ? 'Show cards' : 'Source map'}</button>
        </div>}
        {library?.mapReady === false && <p className={s.notice}>Source mapping is waiting for database setup.</p>}
        {error && <p role="alert" className={s.notice}>{error}</p>}
        {busy === 'list' && <p role="status">Loading your videos…</p>}
        {library && !library.player && all.some(v => v.origin !== 'external') && <p className={s.notice}>
          <LockKeyhole size={16}/> Private playback needs to be configured by an administrator.</p>}
        {library && !library.upload && all.some(v => v.state === 'approved' && v.category !== 'coaching' && v.category !== 'live') &&
          <p className={s.notice}>Uploads are disabled. Your approved videos have not been sent.</p>}
        {player && <section className={s.player}>
          <div><h2 tabIndex={-1} ref={heading}>{player.title}</h2>
            <button onClick={() => setPlayer(undefined)}><X size={16}/> Close player</button></div>
          <iframe title={player.title} src={player.url} referrerPolicy="strict-origin"
            allow="fullscreen; picture-in-picture; encrypted-media" allowFullScreen/>
        </section>}
        {library && !rows.length && <div className={s.empty}>
          <Clapperboard size={26}/><h2>No videos in this collection</h2>
          <p>Approved videos will appear here when you have access.</p></div>}
        {map && rows.length > 0 && <div className={s.sourceTable} aria-label="Video source map">
          <div className={s.colHead}><span>Quality Hub video</span><span>Bunny library</span><span>Video ID</span><span>Access</span></div>
          {rows.slice(current*12,current*12+12).map(v => <div className={s.entry} key={v.id}>
            <div><b dir="auto">{title(v)}</b><SourcePath v={v}/><small>{collections[v.category]}</small>
              {v.duration != null && <small>{clock(v.duration)} · {captions[v.state]}</small>}</div>
            <div><b>{v.library || 'Pending'}</b><small>{v.libraryId ? 'ID '+v.libraryId : 'Not assigned'}</small>
              {v.libraryId && <small>{v.origin === 'external' ? 'External reference' : 'Quality Hub storage'}</small>}</div>
            <div><code>{v.videoId || 'Pending'}</code><SourceInfo v={v}/></div>
            <div>
              {v.playable && (v.state === 'linked' || v.state === 'ready') &&
                <button disabled={!!busy} onClick={() => act(v, 'play')}><Play size={14}/>Play</button>}
              {v.checkable && <button disabled={!!busy} onClick={() => act(v,'check')}>Check status</button>}
              {v.origin === 'external' && !v.playable && <small>Playback locked</small>}
              {v.state === 'approved' && <button onClick={() => setMap(false)}>View card</button>}
            </div>
          </div>)}
        </div>}
        {!map && <div className={s.grid}>
          {rows.slice(current * 12, current * 12 + 12).map(v => {
            const canPlay = v.origin === 'external' ? v.playable && v.state === 'linked' : library?.player && v.state === 'ready';
            const session = v.category === 'live' || v.category === 'coaching';
            const canUpload = (session ? library?.mapReady : library?.upload) && v.state === 'approved';
            const waiting = busy === v.id;
            return <article key={v.id} className={s.card} data-group={v.category}>
              <div className={s.cover} aria-hidden="true">
                <div className={s.graph}>{Array.from({length:41}, (_,i) =>
                  <i key={i} style={{height: (15 + Math.round(56 * Math.sin(i * .42) ** 2 * Math.cos(i * .12) ** 2)) + '%'}}/>)}</div>
                <Film size={26}/>{v.duration != null && <time>{clock(v.duration)}</time>}
              </div>
              <div className={s.body}>
                <div className={s.kicker}>{collections[v.category]}</div>
                <h2 dir="auto">{title(v)}</h2>
                <SourcePath v={v}/>
                <div className={s.meta}>{v.started || v.created ? date.format(new Date(v.started || v.created!)) + ' UK' : session ? 'Awaiting link' : 'Awaiting upload'}
                  {v.offset != null && ' · At ' + clock(v.offset)}</div>
                <SourceInfo v={v}/>
                {v.origin === 'external' && !v.playable && <small>Private playback is locked for this source.</small>}
                <div className={s.actions}>
                  <span data-ready={v.state === 'ready' || v.state === 'linked'}>{v.state === 'ready' ? <Check size={14}/> : <Clock3 size={14}/>}{captions[v.state]}</span>
                  {waiting ? <small role="status">Working…</small> : canPlay ?
                    <button disabled={!!busy} onClick={() => act(v, 'play')}><Play size={14}/>Play</button>
                    : v.checkable ? <button disabled={!!busy} onClick={() => act(v, 'check')}>Check status</button>
                    : canUpload && confirm !== v.id ? <button disabled={!!busy} onClick={() => setConfirm(v.id)}>
                      <ArrowUpFromLine size={14}/>{session ? 'Link' : 'Upload'}</button> : null}
                </div>
                {canUpload && confirm === v.id && <div className={s.confirm}>
                  <p>{session ? 'Link the verified existing recording without uploading a copy?' :
                    v.category === 'general' ? 'Link the existing video or upload if it is new?' :
                    'Upload only this clip to ' + collections[v.category] + '?'}</p>
                  <button disabled={!!busy} onClick={() => act(v, 'upload')}>{session ? 'Confirm link' : 'Confirm upload'}</button>
                  <button onClick={() => setConfirm('')}>Cancel</button></div>}
              </div>
            </article>;
          })}
        </div>}
        {library && <footer><span>Signed in · LMS ID {library.loginId}</span>
          {last > 0 && <div><button disabled={!current} onClick={() => setPage(current - 1)}>Previous</button>
            {current + 1} / {last + 1}<button disabled={current === last} onClick={() => setPage(current + 1)}>Next</button></div>}
        </footer>}
      </>}
    </section>
    {legacy && archive}
  </>;
}
