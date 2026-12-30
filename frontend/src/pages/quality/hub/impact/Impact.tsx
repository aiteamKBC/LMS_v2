import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Link, Navigate, useSearchParams } from 'react-router-dom';
import { ArrowRight, ChevronDown, ClipboardList, Landmark, LogOut, Mail, Menu, MessageSquareQuote,
  PanelLeftClose, PanelLeftOpen, PhoneCall, Presentation, Printer, Projector, RefreshCw, UserRound } from 'lucide-react';
import { formTitle, forms, checked, coverage, impactLink, internalLink, number, percent, periods,
  selection, subset, sum, useHighlights, type Page, type Results, type Snapshot } from './impactData';
import { Details, Trend } from './Evidence';
import { Sidebar } from './CentreNavigation';
import { teamReports } from '../location';
import { NewEraOverview, VideoEvidence } from '../video/VideoEvidence';
import { centreLink, pendingSection, type Identity } from './centreLinks';
import s from './Impact.module.css';

const navigation = [
  ['overview', 'Overview', Landmark], ['sessions', 'PR & MCM Reviews', ClipboardList],
  ['teaching', 'Live Teaching', Presentation], ['calls', 'Call Quality', PhoneCall],
  ['emails', 'Emails', Mail], ['feedback', 'Feedback', MessageSquareQuote],
] as const;

function ReportingPeriod({ review }: {review: boolean}) {
  const [params, setParams] = useSearchParams();
  const custom = params.has('from') || params.has('to');
  const period = params.get('period');
  // Both date inputs can change before BrowserRouter commits the first navigation.
  const latest = useRef(params);
  useLayoutEffect(() => { latest.current = params; }, [params]);
  function change(key: string, value: string) {
    const next = new URLSearchParams(latest.current);
    if (key === 'period') {
      next.delete('from'); next.delete('to');
      if (value === 'custom') next.set('from', new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/London' }).format(new Date()));
    }
    if (!value || value === 'custom') next.delete(key);
    else next.set(key, value);
    latest.current = next;
    setParams(next);
  }
  return <div className={s.period}>
    <select aria-label="Reporting period" value={custom ? 'custom' : period || (review ? '' : 'all')}
      onChange={e => change('period', e.target.value)}>
      {review && <option value="">Default periods</option>}
      {Object.entries(periods).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
      <option value="custom">Custom dates</option>
    </select>
    {custom && <>
      <input aria-label="From (UK date)" type="date" max={params.get('to') || undefined}
        value={params.get('from') || ''} onChange={e => change('from', e.target.value)}/>
      <input aria-label="To (UK date)" type="date" min={params.get('from') || undefined}
        value={params.get('to') || ''} onChange={e => change('to', e.target.value)}/>
    </>}
  </div>;
}

export function Impact({ onLogout, identity, canViewTeam }: {
  onLogout?: () => void; identity?: Identity; canViewTeam: boolean;
}) {
  const [params, setParams] = useSearchParams();
  const requested = params.get('page') || 'overview';
  const pending = pendingSection(requested);
  const page = navigation.find(([key]) => key === requested)?.[0] ?? 'overview';
  const sidebar = { identity, page: pending?.[0] ?? requested };
  const [collapsed, collapse] = useState(false);
  const [account, showAccount] = useState(false);
  const drawer = useRef<HTMLDialogElement>(null);
  const userMenu = useRef<HTMLDivElement>(null);
  const show = !pending && params.get('present') === '1';
  const { results, refresh } = useHighlights(!pending);
  const [revision,update] = useState(0);
  useEffect(() => {
    if (window.scrollY) window.scrollTo({ top: 0, behavior: 'instant' });
  }, [requested]);
  useEffect(() => {
    if (!account) return;
    const hide = (event: Event) => { if (!userMenu.current?.contains(event.target as Node)) showAccount(false); };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { showAccount(false); userMenu.current?.querySelector('button')?.focus(); }
    };
    document.addEventListener('pointerdown', hide);
    document.addEventListener('focusin', hide);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', hide);
      document.removeEventListener('focusin', hide);
      document.removeEventListener('keydown', escape);
    };
  }, [account]);
  if ((!pending && requested !== page) || params.has('record') || params.has('detail'))
    return <Navigate replace to={impactLink(params, 'overview')}/>;
  function present() {
    const next = new URLSearchParams(params);
    if (show) next.delete('present'); else next.set('present', '1');
    setParams(next);
  }
  return <div className={s.frame} data-collapse={collapsed || show}>
    <div className={s.root}>
      <a className={s.skip} href="#impact">Skip to content</a>
      <aside className={s.rail}><Sidebar {...sidebar}/></aside>
      <dialog ref={drawer} className={s.drawer} onClick={e => { if (e.target === drawer.current) drawer.current.close(); }}>
        <Sidebar {...sidebar} close={() => drawer.current?.close()}/>
      </dialog>
      <div className={s.main}>
        <header className={s.utility}>
          {!show && <>
            <button className={s.mobile} aria-label="Open navigation" onClick={() => drawer.current?.showModal()}><Menu size={18}/></button>
            <button className={s.desktop} aria-label={collapsed ? 'Expand navigation' : 'Collapse navigation'} onClick={() => collapse(!collapsed)}>
              {collapsed ? <PanelLeftOpen size={18}/> : <PanelLeftClose size={18}/>}
            </button>
            <nav aria-label="Executive view" className={s.switcher}>
              <span aria-current="page">Quality &amp; Impact</span>
              <Link to={internalLink(params)}>Internal Quality</Link>
            </nav>
          </>}
          {!pending ? <>
            <ReportingPeriod review={page === 'sessions' || page === 'overview'}/>
            <button onClick={()=>{refresh();update(n=>n+1)}} title="Refresh data" aria-label="Refresh data"><RefreshCw size={16}/></button>
            <button onClick={present} aria-pressed={show}><Projector size={16}/>{show ? 'Exit presentation' : 'Present'}</button>
            <button aria-label="Print" title="Print" onClick={() => window.print()}><Printer size={16}/></button>
          </> : <div className={s.period}/>}
          {!show && <div ref={userMenu} className={s.userMenu}>
            <button aria-label="Account" aria-expanded={account} onClick={() => showAccount(!account)}><UserRound size={16}/><ChevronDown size={13}/></button>
            {account && <div><Link to="/choose-workspace">Workspaces</Link>
              {canViewTeam && <Link to={teamReports()} state={{ reportOrigin: params.toString() }}>Quality Team · Read-only</Link>}
              {onLogout && <button onClick={onLogout}><LogOut size={14}/>Sign out</button>}</div>}
          </div>}
        </header>
        <main className={s.canvas} id="impact" tabIndex={-1}>
          {!pending && page !== 'overview' && !show && <nav className={s.destinations} aria-label="Quality and impact">
            {navigation.map(([key, title, Icon]) => <Link key={key} to={impactLink(params, key)} aria-current={page === key ? 'page' : undefined}>
              <Icon size={15} aria-hidden="true"/>{title}
            </Link>)}
          </nav>}
          {pending && ['videos','video-library','testimonials'].includes(pending[0])
            ? <VideoEvidence key={pending[0]} entry={pending[0]}/> : pending ? <section className={s.heading}>
            <div className={s.eyebrow}>Evidence Centre</div>
            <h1>{pending[1]}</h1>
            <p>No data source is connected to this section yet.</p>
            <Link className={s.textLink} to={impactLink(params, 'overview')}>Back to overview <ArrowRight size={16}/></Link>
          </section> : params.get('from') && params.get('to') && params.get('from')! > params.get('to')!
            ? <p role="alert">Choose an end date on or after the start date.</p>
            : page === 'overview' ? <Overview results={results} revision={revision}/> : <Details page={page} results={results}/>}
        </main>
      </div>
    </div>
  </div>;
}

function read(data: Snapshot | 'failed' | undefined, render: (d: Snapshot) => ReactNode) {
  if (!data || data === 'failed') return <span role="status">{data ? 'Read failed · refresh to retry' : 'Loading…'}</span>;
  return render(data);
}

function Overview({ results,revision }: { results: Results;revision:number }) {
  const [p] = useSearchParams();
  const { sessions, teaching, feedback, calls } = results;
  const url = (page: Page, tab?: string) => impactLink(p, page, tab);
  const totals = [
    ['PR AI reports', read(sessions, d => number(sum(subset(d, p, 'PR')).total)), url('sessions', 'pr')],
    ['MCM AI reports', read(sessions, d => number(sum(subset(d, p, 'MCM')).total)), url('sessions', 'mcm')],
    ['Held lectures', read(teaching, d => number(sum(subset(d, p)).total)), url('teaching')],
    ['AI-rated calls', read(calls, d => number(sum(subset(d, p)).ratedCalls)), url('calls')],
    ['Feedback responses', read(feedback, d => number(sum(subset(d, p)).total)), url('feedback')],
  ] as const;
  const areas = [
    ...(['PR', 'MCM'] as const).map(kind => ({
      title: kind === 'PR' ? 'Progress reviews' : 'Monthly coaching meetings',
      text: 'Completed AI reports and historical human reviews shown separately.',
      link: url('sessions', kind.toLowerCase()),
      chips: [read(sessions, d => number(sum(subset(d, p, kind)).total) + ' AI reports'),
        read(results.history, d => number(sum(subset(d, p, kind)).total) + ' IQA reviews')],
    })),
    { title: 'Live teaching', text: 'Teaching sessions with verified timing and AI analysis coverage.',
      link: url('teaching'), chips: [read(teaching, d => number(sum(subset(d, p)).total) + ' held'),
        read(teaching, d => number(sum(subset(d, p)).positive) + ' analysed')] },
    { title: 'Call quality', text: 'Answered calls, recordings and the ratings on those recordings.',
      link: url('calls'), chips: [read(calls, d => number(sum(subset(d, p)).answered) + ' answered'),
        read(calls, d => number(sum(subset(d, p)).base) + ' rated recordings')] },
    { title: 'Emails', text: 'Check the availability and scope of verified reply times.',
      link: url('emails'), chips: ['Timing not connected'] },
    { title: 'Feedback', text: 'Completed responses and positive classifications by form type.',
      link: url('feedback'), chips: [read(feedback, d => number(forms(subset(d, p)).length) + ' form types'),
        read(feedback, d => number(sum(subset(d, p)).total) + ' responses')] },
  ];
  return <>
    <div className={s.hero}>
      <div className={s.eyebrow}>Kent Business College</div>
      <h1>Evidence of impact.<br/>Every claim connected.</h1>
      <p>Explore coaching, teaching and learner support, with the sample size and source behind each result.</p>
      <div className={s.actions}>
        <Link to={url('sessions', 'pr')}>Coaching &amp; reviews</Link>
        <Link to={url('teaching')}>Live teaching</Link>
        <Link to={url('calls')}>Call quality <ArrowRight size={16}/></Link>
        <Link className={s.outline} to={url('feedback')}>Explore feedback</Link>
      </div>
      <div className={s.totals}>
        {totals.map(([label, value, link]) => <Link key={label} to={link}><span>{label}</span><strong>{value}</strong></Link>)}
      </div>
      <small>{!p.get('period') && !p.get('from') && !p.get('to') ?
        'PR · current and previous two months   /   MCM · current month   /   Other areas · all time' : selection(p).label} · UK dates</small>
    </div>
    {p.get('present')!=='1' && <NewEraOverview href={centreLink(p,'videos')} rev={revision}/>}
    <section className={s.section}>
      <div className={s.sectionTitle}>
        <div><h2>Respondent feedback</h2><p>Completed LMS forms by response volume</p></div>
        <Link className={s.outline} to={url('feedback')}>Explore feedback</Link>
      </div>
      {read(feedback, data => {
        const rows = subset(data, p);
        return <>
          {rows.length ? <div className={s.four}>
            {forms(rows).slice(0, 4).map(row => <Link key={row.group} className={s.card}
              to={impactLink(p, 'feedback', 'breakdown', row.group)}>
              <strong>{percent(row.positive, row.total)}</strong>
              <h3>{formTitle(row.group)}</h3>
              <p>{number(row.positive)} of {number(row.total)} positive</p>
            </Link>)}
          </div> : <p>No eligible responses in this period.</p>}
          <p className={s.caption}>{coverage(rows)} · Data checked {checked(data.asOf)}</p>
        </>;
      })}
    </section>
    <section className={s.section}>
      <div className={s.sectionTitle}><div><h2>Evaluation areas</h2><p>Open an area to check the evidence behind its results.</p></div></div>
      <div className={s.three}>
        {areas.map(area => <Link className={s.area} to={area.link} key={area.title}>
          <h3>{area.title}</h3><p>{area.text}</p>
          <div>{area.chips.map((chip, i) => <span key={i}>{chip}</span>)}</div>
          <b>Open area <ArrowRight size={15}/></b>
        </Link>)}
      </div>
    </section>
    <section className={s.section}>
      <h2>Feedback over time</h2>
      {read(feedback, d => <Trend rows={subset(d, p)} title="Positive responses" filter/>)}
    </section>
  </>;
}
