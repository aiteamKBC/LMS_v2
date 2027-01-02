import { MeetingLink } from './video/MeetingFeed';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { SessionList } from './SessionList';
import { SessionDetail } from './SessionDetail';
import { CallDetail } from './CallDetail';
import detail from './SessionDetail.module.css';
import { ArrowLeft, X } from 'lucide-react';
import { readLearnerJson } from '@/api/learnerRead';
import { LiveContext, distinct, PR_MCM_START_DAY, type LiveData, type Session, type Booking, type SessionAssessment,
  type LectureCall, type LectureLinks } from './liveData';
import { type hubLocation, useHubQuery, useReportOrigin } from './location';
import { SessionAnalytics, FeedbackAnalytics, CallAnalytics } from './Analytics';
import { CallQueue } from './Operations';
import { TeachingAnalysis } from './TeachingAnalysis';
import { dateLabel, inPeriod, percent } from './previewData';
import { LectureChecklist } from './LectureChecklist';
import {
  Badge,
  DataTable,
  DateFilters,
  Filter,
  Metric,
  PageHeading,
  Panel,
  Progress,
  Refresh,
  ResetFilters,
  SearchFilter,
} from './ui';
import { HorizontalBars, MonthlyBars, SentimentDonut } from './Charts';
import { segments } from './chartPalette';
import styles from './QualityHub.module.css';
import { ManagerToday } from './ManagerToday';
import { ManagerFilters } from './ManagerFilters';

type Route = NonNullable<ReturnType<typeof hubLocation>>;

type UpdateAssessment = (id: string, assessment: SessionAssessment) => void;

function Detail({ id, data, updateAssessment, manager }: { id: string; data: LiveData; updateAssessment: UpdateAssessment; manager: boolean }) {
  const origin = useReportOrigin();
  const { update } = useHubQuery();
  const navigate = useNavigate();
  const dialog = useRef<HTMLDialogElement>(null);
  const s = data.sessions?.find((r) => r.id === id);
  const call = data.calls?.find((r) => r.id === id);
  const lectures = data.lectureLinks?.byCall.get(id);
  const response = data.responses?.find((r) => r.id === id);
  const lesson = data.teaching?.find((r) => r.id === id);
  const close = () => origin?.direct
    ? navigate({ search: origin.search }, { replace: true })
    : update({ record: null, detail: null, criterion: null });
  useEffect(() => {
    const element = dialog.current;
    const previous = document.activeElement as HTMLElement;
    element?.showModal();
    return () => {
      element?.close();
      previous?.focus();
    };
  }, []);
  if (s) return <SessionDetail session={s} start={data.start} dialog={dialog} close={close} updateAssessment={updateAssessment}
    manager={manager} returnLabel={origin && (origin.direct ? origin.label : 'Back to reports')} />;
  if (lesson) {
    const links = data.lectureLinks;
    const calls = links ? links.byLecture.get(id) ?? [] : links === null ? null : undefined;
    return (
      <dialog ref={dialog} className={`${styles.dialog} ${detail.dialog} ${styles.lectureDialog}`}
        aria-labelledby="report-title" onCancel={event => { event.preventDefault(); close(); }}>
        <LectureChecklist lesson={lesson} calls={calls} close={close} />
      </dialog>
    );
  }
  if (call) return <CallDetail call={call} lectures={lectures} dialog={dialog} close={close} />;
  const title = response?.type || 'Record unavailable';
  return (
    <dialog
      className={styles.dialog}
      ref={dialog}
      aria-labelledby="report-title"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <div className={styles.dialogHeader}>
        <div>
          <span className={styles.eyebrow}>QUALITY HUB · READ-ONLY</span>
          <h2 id="report-title">{title}</h2>
        </div>
        <button className={styles.iconButton} aria-label="Close record" onClick={close}>
          <X />
        </button>
      </div>
      <div className={styles.dialogBody}>
        {response && (
          <Panel title={response.text} description={dateLabel(response.date)}>
            <p>
              {response.name} · {response.sentiment} · {response.score ?? '—'} / 100
            </p>
          </Panel>
        )}
      </div>
    </dialog>
  );
}

function Overview({ data }: { data: LiveData }) {
  const { params, href } = useHubQuery();
  const rows = data.sessions.filter((s) => inPeriod(s.date, params));
  const old = rows.filter((s) => s.old);
  const calls = data.callsUnavailable ? undefined : data.calls.filter((c) => inPeriod(c.date, params));
  const feedback = data.responses.filter((r) => !r.tForm && inPeriod(r.date, params));
  const sentiment = segments(['Positive', 'Neutral', 'Negative', 'Unscored']).map((v) => ({
    ...v,
    count: feedback.filter((r) => r.sentiment === v.label).length,
  }));
  return (
    <>
      <PageHeading title="Quality overview" description="Quality Hub · UK reporting dates" />
      <MeetingLink />
      <div className={styles.metrics4}>
        <Metric
          title="New Criteria"
          value={rows.filter((r) => r.answers.length).length}
          note="Completed AI suggestions since 1 Oct 2026"
          tone="purple"
          to={href({ page: 'sessions', criteria: 'new' })}
        />
        <Metric
          title="Old Criteria"
          value={old.length}
          note="Original AI reports"
          to={href({ page: 'sessions', criteria: 'old' })}
        />
        <Metric
          title="Matched calls"
          value={calls ? calls.length : 'Unavailable'}
          note={calls ? calls.filter((c) => c.answered).length + ' answered' : 'Check the Engagement connection'}
          tone="blue"
          to={href({ page: 'calls' })}
        />
        <Metric
          title="Respondent feedback"
          value={feedback.length}
          note={sentiment[0].count + ' positive responses'}
          tone="green"
          to={href({ page: 'feedback' })}
        />
      </div>
      <div className={styles.grid2}>
        <Panel title="Monthly quality trend" description="Old Criteria · Original overall ratings">
          <MonthlyBars
            segments={segments(['Red', 'Amber', 'Green', 'No rating'])}
            rows={distinct(old.map((s) => s.date.slice(0, 7))).map((period) => ({
              period,
              values: ['red', 'amber', 'green', null].map(
                (rag) => old.filter((s) => s.date.startsWith(period) && s.old.rag === rag).length,
              ),
            }))}
          />
        </Panel>
        <Panel title="Response sentiment" description="Completed LMS responses">
          <SentimentDonut values={sentiment} />
        </Panel>
      </div>
      <Panel title="Corrective actions" action={<Link to={href({ page: 'actions' })}>View actions</Link>}>
        <p>
          {data.tickets.length} tickets · {data.plans.length} plans · {data.findings.length} findings
        </p>
      </Panel>
    </>
  );
}
function Coverage({ data }: { data: LiveData }) {
  const now = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/London' }).format(new Date());
  const rows = data.sessions.filter((s) => s.active && s.matched && s.answers.length);
  return (
    <>
      <PageHeading
        title="IQA coverage"
        period={false}
        description="Active LMS learners · New Criteria with verified bookings"
      />
      <div className={styles.grid2}>
        {['PR', 'MCM'].map((k) => {
          const start = new Date(now + 'T12:00:00Z');
          const day = start.getUTCDate();
          start.setUTCDate(1);
          start.setUTCMonth(start.getUTCMonth() - (k === 'PR' ? 3 : 1));
          const end = new Date(start);
          end.setUTCMonth(end.getUTCMonth() + 1, 0);
          start.setUTCDate(Math.min(day, end.getUTCDate()));
          const from = start.toISOString().slice(0, 10);
          const list = rows.filter((s) => s.kind === k && s.date >= from && s.date <= now);
          const signed = list.filter((s) =>
            data.signed.some((a) => a.source_type === 'session_report' && a.source_id === s.id),
          ).length;
          return (
            <Panel
              key={k}
              title={k === 'PR' ? 'Progress Review' : 'Monthly Coaching'}
              description={from + ' to ' + now + ' (UK)'}
            >
              <div className={styles.coverageValue}>
                <strong>{percent(signed, list.length)}</strong>
                <span>
                  {signed} signed / {list.length} eligible
                </span>
              </div>
              <Progress value={signed} total={list.length} label={k} />
            </Panel>
          );
        })}
      </div>
      <p>Historical IQA and old assessments are excluded from this view.</p>
    </>
  );
}
function Actions({ data, location }: { data: LiveData; location: Route }) {
  const { page, mode } = location;
  const sets =
    page === 'actions'
      ? (['tickets', 'plans', 'findings'] as const)
      : page === 'feedback'
        ? (['findings'] as const)
        : page === 'plans'
          ? (['plans'] as const)
          : mode === 'team'
            ? (['tickets', 'plans'] as const)
            : (['tickets'] as const);
  return (
    <>
      <PageHeading
        title={
          page === 'actions'
            ? 'Corrective actions'
            : page === 'plans'
              ? 'Action Plans'
              : page === 'feedback'
                ? 'Internal findings'
                : 'Tickets'
        }
        period={false}
        description="Records in Quality Hub · All time"
      />
      {page === 'actions' && (
        <div className={styles.metrics3}>
          {sets.map((key) => (
            <Metric key={key} title={key} value={data[key].length} note="Recorded in Quality Hub" />
          ))}
        </div>
      )}
      {sets.map((key) => (
        <Panel
          key={key}
          title={key === 'plans' ? 'Action plans' : key === 'tickets' ? 'Tickets' : 'Internal findings'}
        >
          {data[key].length ? (
            <DataTable headers={['Title', 'Status', 'Owner', 'Due date']}>
              {data[key].map((r) => (
                <tr key={r.id}>
                  <td>{r.title}</td>
                  <td>{r.status}</td>
                  <td>{r.owner || '—'}</td>
                  <td>{dateLabel(r.due || '')}</td>
                </tr>
              ))}
            </DataTable>
          ) : (
            <div className={styles.emptyWork}>No {key} recorded.</div>
          )}
        </Panel>
      ))}
    </>
  );
}
function sources({ page, tab }: Pick<Route, 'page' | 'tab'>) {
  if (page === 'iqa') return ['sessions'];
  if (page === 'today') return ['sessions', 'history', 'teaching', 'calls', 'feedback', 'actions'];
  if (page === 'overview') return ['sessions', 'calls', 'feedback', 'actions'];
  if (page === 'calls' || tab === 'calls') return ['calls', 'actions'];
  if (page === 'feedback' && tab !== 'findings') return ['feedback'];
  if (page === 'teaching') return ['teaching'];
  if (['tickets', 'plans', 'actions', 'feedback'].includes(page)) return ['actions'];
  if (tab === 'human') return ['history'];
  return ['sessions', 'actions'];
}

export function LiveHub({ location }: { location: Route }) {
  const [data, setData] = useState<LiveData>();
  const [errors, setErrors] = useState<string[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [wait, setWait] = useState<'loading' | 'slow' | 'timeout'>('loading');
  const { mode, page, tab, record } = location;
  const teamIqa = mode === 'team' && page === 'iqa';
  const origin = useReportOrigin();
  const back = origin && (
    <Link className={styles.secondaryButton} to={{ search: origin.search }} replace>
      <ArrowLeft size={15} aria-hidden="true" /> {origin.label}
    </Link>
  );
  const [lectureLinks, setLectureLinks] = useState<LectureLinks | null>();
  useEffect(() => {
    if (page !== 'teaching' && !(page === 'reports' && tab === 'calls') && !(mode === 'team' && page === 'calls')) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLectureLinks(undefined);
    readLearnerJson<{ lectureCalls: LectureCall[] | null }>('/coach_api/qms/hub/lecture-calls/', {
      signal, cache: 'no-store',
    }).then(({ lectureCalls }) => {
      if (signal.aborted) return;
      if (!Array.isArray(lectureCalls)) return setLectureLinks(null);
      const links: LectureLinks = { byLecture: new Map(), byCall: new Map() };
      for (const call of lectureCalls) {
        links.byCall.set(call.id, call.lectures);
        for (const lecture of call.lectures) {
          const group = links.byLecture.get(lecture.id) ?? [];
          group.push(call);
          links.byLecture.set(lecture.id, group);
        }
      }
      setLectureLinks(links);
    }).catch(() => {
      if (!signal.aborted) setLectureLinks(null);
    });
    return () => controller.abort();
  }, [mode, page, tab]);
  const updateAssessment = useCallback<UpdateAssessment>((id, { state, version, answers, programmeVersion, ksbs }) => {
    setData((current) => current && ({
      ...current,
      sessions: current.sessions.map((s) => s.id === id
        ? { ...s, state, version, answers, programmeVersion, ksbs }
        : s),
    }));
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const required = sources({ page, tab });
    const timer = teamIqa ? window.setTimeout(() => setWait('slow'), 5000) : undefined;
    const deadline = teamIqa ? window.setTimeout(() => {
      controller.abort();
      setWait('timeout');
      setErrors(['sessions']);
    }, 30_000) : undefined;
    const stopTimers = () => {
      window.clearTimeout(timer);
      window.clearTimeout(deadline);
    };
    Promise.allSettled(
      required.map((source) =>
        readLearnerJson<Partial<LiveData>>('/coach_api/qms/hub/' + source + '/' +
          (mode === 'team' && source === 'sessions' ? '?scope=team' : ''), {
          signal: controller.signal,
          cache: 'no-store',
          ...(attempt > 0 && { force: true }),
        }),
      ),
    ).then((results) => {
      if (controller.signal.aborted) return;
      const failed = required.filter((_, i) => results[i].status === 'rejected');
      const callsUnavailable = page === 'overview' && failed.length === 1 && failed[0] === 'calls';
      if (failed.length && !callsUnavailable && page !== 'today') {
        setErrors(failed);
        return;
      }
      const response = Object.assign(
        {},
        ...results.map((r) => (r.status === 'fulfilled' ? r.value : {})),
      ) as LiveData;
      if (page === 'today') setErrors(failed);
      if (callsUnavailable) response.callsUnavailable = true;
      else if (response.calls && page !== 'today')
        for (const c of response.calls)
          c.review = response.signed.some((s) => s.source_type === 'engagement_call' && s.source_id === c.id)
            ? 'Signed'
            : 'Not started';
      if (teamIqa) {
        if (!Array.isArray(response.sessions) || !response.start ||
            response.sessions.some(row => !row?.id || !row.date || !Array.isArray(row.answers))) {
          setErrors(['sessions']);
          return;
        }
        response.sessions = response.sessions.filter(s => s.date >= PR_MCM_START_DAY && s.endedLms && s.matched)
          .map(s => ({ ...s, old: null }));
        response.unmatched = [];
      }
      setData(response);
    }).finally(stopTimers);
    return () => { stopTimers(); controller.abort(); };
  }, [mode, page, tab, teamIqa, attempt]);
  if (errors.length && page !== 'today')
    return (
      <div className={styles.notice} role="alert">
        Unable to load {errors.join(', ')}. {teamIqa ? <>
          {wait === 'timeout' && 'The session request took too long. '}
          <button type="button" className={styles.secondaryButton} onClick={() => {
            setErrors([]);
            setWait('loading');
            setAttempt(n => n + 1);
          }}>Retry sessions</button>
        </> : <>No sample records are substituted. <Refresh /></>}
        {back}
      </div>
    );
  if (!data)
    return (
      <div className={styles.card} role="status">
        {teamIqa ? wait === 'slow' ? 'Still waiting for session reports…' : 'Loading session reports…' : 'Loading quality records…'}
        {back}
      </div>
    );
  const executive = mode === 'executive';
  const content =
    page === 'today' ? (
      <ManagerToday data={data} unavailable={errors} />
    ) : page === 'overview' ? (
      <Overview data={data} />
    ) : page === 'calls' || tab === 'calls' ? (
      mode === 'team' || page === 'reports' ? (
        <CallQueue embedded={mode === 'manager'} />
      ) : (
        <CallAnalytics manager={!executive} />
      )
    ) : page === 'feedback' && tab !== 'findings' ? (
      <FeedbackAnalytics detailed={!executive} />
    ) : page === 'teaching' ? (
      <TeachingAnalysis lectures={data.teaching} />
    ) : page === 'coverage' ? (
      <Coverage data={data} />
    ) : ['reports', 'analytics', 'iqa', 'sessions'].includes(page) ? (
      <Reports data={data} location={location} inspection={!!origin} />
    ) : (
      <Actions data={data} location={location} />
    );
  const live = { ...data, lectureLinks };
  return (
    <LiveContext.Provider value={live}>
      {back}
      {content}
      {record && <Detail key={record} id={record} data={live} updateAssessment={updateAssessment} manager={location.mode !== 'executive'} />}
    </LiveContext.Provider>
  );
}

function Reports({ data, location, inspection }: { data: LiveData; location: Route; inspection: boolean }) {
  const { params, href } = useHubQuery();
  const executive = location.mode === 'executive';
  const detail = ['reports', 'iqa'].includes(location.page);
  const team = location.mode === 'team';
  const old = !team && params.get('criteria') === 'old';
  const all = !team && params.get('criteria') === 'all';
  const human = location.tab === 'human';
  const managerReports = location.mode === 'manager' && location.page === 'reports';
  const managerAnalytics = location.mode === 'manager' && location.page === 'analytics';
  const teamIqa = location.mode === 'team' && location.page === 'iqa';
  const compactFilters = managerAnalytics || (teamIqa && !inspection);
  const scope = params.get('meetings') ?? 'ended';
  const scoped = !old && !all && !human;
  const completedOnly = inspection || (!old && !human && params.get('status') === 'completed');
  const completedLink =
    '?' +
    new URLSearchParams({ mode: location.mode, page: location.page, criteria: 'new', status: 'completed', meetings: 'any' });
  const totalCompleted = data.sessions?.filter((s) => s.answers.length).length ?? 0;
  const options = [
    ['new', 'New Criteria'],
    ['old', 'Old Criteria'],
    ['all', 'All'],
  ] as [string, string][];
  const completedShortcut = !human && !old && !completedOnly && totalCompleted > 0 && (
    <Link className={styles.secondaryButton} to={completedLink}>
      View all completed reports ({totalCompleted})
    </Link>
  );
  const nav = (
    <div className={styles.inlineFilters}>
      {executive && (
        <nav className={styles.segmented}>
          {location.tabs.map((t) => (
            <Link
              key={t.id}
              aria-current={location.tab === t.id ? 'page' : undefined}
              to={href({ tab: t.id })}
            >
              {t.label}
            </Link>
          ))}
        </nav>
      )}
      {!team && !human && <Filter label="Assessment criteria" name="criteria" options={options} defaultValue="new" />}
      {scoped && (
        <Filter label="Meeting scope" name="meetings" defaultValue="ended" options={[
          ['ended', 'Ended in LMS'], ['native', 'LMS-created only'], ['any', 'All sources'],
        ]} />
      )}
      {!human && !old && (
        <Filter
          label="AI status"
          name="status"
          all="All statuses"
          options={[['completed', 'Completed only']]}
        />
      )}
      {!teamIqa && completedShortcut}
    </div>
  );
  const matches = (r: { date: string; kind: string; coach: string }) =>
    (!params.get('kind') || r.kind === params.get('kind')) &&
    (!params.get('coach') || r.coach === params.get('coach')) &&
    inPeriod(r.date || '', params);
  const filter = (
    <div className={styles.filters}>
      {!managerReports && !compactFilters && !inspection && <Filter label="Session type" name="kind" all="PR and MCM" options={['PR', 'MCM']} />}
      <Filter
        label="Coach"
        name="coach"
        all="All coaches"
        options={distinct((data.sessions ?? data.history).map((r) => r.coach))}
      />
      {!human && !managerReports && !compactFilters && !inspection && <SearchFilter />}
      <DateFilters prefix="Session" />
      {!compactFilters && <ResetFilters />}
      {!executive && !compactFilters && <Refresh />}
    </div>
  );
  const managerFilters = compactFilters && <ManagerFilters leading={<>
    <Filter label="Session type" name="kind" all="PR and MCM" options={['PR', 'MCM']} />
    {!human && <SearchFilter />}
    <ResetFilters /><Refresh />
  </>}>{nav}{filter}</ManagerFilters>;
  if (human) {
    const history = data.history.filter(matches);
    return (
      <>
        <PageHeading title="Historical human IQA" description="Old Criteria · Original source statuses" />
        {managerFilters || <>{nav}{filter}</>}
        <Panel
          title={history.length + ' historical reviews'}
          description="Completed and draft reviews are separate from AI reports and current signatures."
        >
          <DataTable headers={['Date', 'Session', 'Coach', 'Status', 'Red', 'Amber', 'Green / Gold']}>
            {history.map((h) => (
              <tr key={h.id}>
                <td>{h.date ? dateLabel(h.date) : '—'}</td>
                <td>{h.kind}</td>
                <td>{h.coach || '—'}</td>
                <td>{h.status}</td>
                {[['red'], ['amber'], ['green', 'gold']].map((keys) => (
                  <td key={keys[0]}>{(h.metrics ?? []).filter((m) => keys.includes(m[1])).length}</td>
                ))}
              </tr>
            ))}
          </DataTable>
        </Panel>
      </>
    );
  }
  const query = (params.get('q') || '').toLowerCase();
  const matchText = (s: Booking & Pick<Session, 'detail'>) =>
    matches(s) &&
    [
      s.learner,
      s.coach,
      s.programme,
      s.kind,
      s.kind === 'PR' ? 'Progress Review' : 'Monthly Coaching Meeting',
      s.detail?.sessionId === s.id ? s.detail.subject : '',
    ]
      .join(' ')
      .toLowerCase()
      .includes(query);
  const rows = data.sessions.filter(
    (s) =>
      matchText(s) &&
      (inspection || !scoped || scope === 'any' || (s.endedLms && (scope !== 'native' || s.nativeLms))) &&
      (!completedOnly || s.answers.length > 0) &&
      (old ? !!s.old : all ? true : s.date >= data.start) &&
      (!old || !params.get('rag') || s.old?.rag === params.get('rag')),
  );
  const done = rows.filter((s) => s.answers.length);
  if (inspection) return (
    <>
      <PageHeading title="Session reports" description={'Read-only · New criteria · UK meetings from ' + dateLabel(PR_MCM_START_DAY)} />
      {filter}
      <SessionList sessions={rows} />
    </>
  );
  const answers = done.flatMap((r) => r.answers);
  const values = (list: typeof answers) =>
    ['red', 'amber', 'green'].map((t) => list.filter((a) => a.rag === t).length);
  const labels = segments(['Red', 'Amber', 'Green']);
  const byMonth = distinct(done.map((s) => s.date.slice(0, 7))).map((period) => ({
    period,
    values: values(done.filter((r) => r.date.startsWith(period)).flatMap((r) => r.answers)),
  }));
  if (old && !detail)
    return (
      <>
        {!executive && nav}
        <SessionAnalytics executive={executive} />
        {params.get('list') === 'expanded' ? (
          <SessionList sessions={rows} />
        ) : (
          <Link className={styles.secondaryButton} to={href({ list: 'expanded' })}>
            Open session list
          </Link>
        )}
      </>
    );
  const unmatched = data.unmatched.filter(matchText);
  const state = (s: Session) => (s.answers.length ? 'Completed' : s.state);
  return (
    <>
      {teamIqa ? (
        <div className={styles.iqaHeading}>
          <div>
            <h2>Session IQA</h2>
            <p>Progress reviews (PR) and monthly coaching (MCM) · UK session dates</p>
          </div>
          {completedShortcut}
        </div>
      ) : executive && (
        <PageHeading
          title="Session quality"
          description="Progress reviews and monthly coaching · UK session dates"
        />
      )}
      {managerReports ? (
        <div className={styles.reportControls}>
          {nav}
          {filter}
        </div>
      ) : (
        managerFilters || <>{nav}{filter}</>
      )}
      {!old && !managerReports && (
        <>
          <div className={styles.scopeNote}>
            New Criteria · From {team ? dateLabel(PR_MCM_START_DAY) + ' · UK meeting start' : '1 Oct 2026'} · AI suggestions only.{' '}
            {all
              ? 'One row per session, with original scores shown separately.'
              : scope === 'any' ? 'Only verified sessions can be assessed.' : 'LMS bookings with recorded meeting start and end times.'}{' '}
            {!team && <Link to={href({ criteria: 'old', offset: null })}>View Old Criteria</Link>}
          </div>
          <div className={styles.metrics3}>
            <Metric title="Completed AI reports" value={done.length} note="New Criteria · PR 18 / MCM 15" />
            <Metric
              title="Criteria assessed"
              value={answers.length}
              tone="purple"
              note="Includes calculated duration and review timing"
            />
            <Metric
              title="Red criteria"
              value={answers.filter((a) => a.rag === 'red').length}
              tone="red"
              note="Evidence to review across all completed reports"
            />
          </div>
          {answers.length > 0 && (
            <div className={styles.grid2 + ' ' + styles.sessionCharts}>
              <Panel title="Rating distribution" description="New Criteria · Criterion outcomes">
                <HorizontalBars
                  percentScale
                  segments={labels}
                  rows={['PR', 'MCM'].map((kind) => ({
                    label: kind,
                    values: values(done.filter((r) => r.kind === kind).flatMap((r) => r.answers)),
                  }))}
                />
              </Panel>
              <Panel title="Monthly quality trend" description="New Criteria · Counts of criterion ratings">
                <MonthlyBars segments={labels} rows={byMonth} />
              </Panel>
            </div>
          )}
          {!answers.length && (
            <Panel
              title={
                totalCompleted
                  ? 'No completed reports match these filters'
                  : 'No completed assessments with the new criteria'
              }
            >
              {totalCompleted > 0 && (
                <p>
                  <Link to={completedLink}>
                    Show all {totalCompleted} completed reports across all coaches
                  </Link>
                </p>
              )}
              <p>
                {!team && 'Historical scores are available under Old Criteria. '}Open a session to check its evidence
                status.
              </p>
            </Panel>
          )}
          <div className={styles.statStrip} role={teamIqa ? 'group' : undefined} aria-label={teamIqa ? 'Session status' : undefined}>
            {distinct(rows.filter((r) => r.date >= data.start).map(state)).map((label) => (
              <div key={label}>
                <span>{label}</span>
                <strong>{rows.filter((r) => state(r) === label).length}</strong>
              </div>
            ))}
          </div>
        </>
      )}
      <SessionList sessions={rows} />
      {!old && (!scoped || scope === 'any') && !completedOnly && !!unmatched.length && (
        <details className={styles.card}>
          <summary>{unmatched.length} LMS bookings without a verified session link</summary>
          <p>Scheduled dates only. Excluded from the totals above.</p>
          <DataTable headers={['Learner', 'Type', 'Scheduled', 'Coach']}>
            {unmatched.map((b) => (
              <tr key={b.id}>
                <td>{b.learner}</td>
                <td>{b.kind}</td>
                <td>{dateLabel(b.date)}</td>
                <td>{b.coach}</td>
              </tr>
            ))}
          </DataTable>
        </details>
      )}
    </>
  );
}
