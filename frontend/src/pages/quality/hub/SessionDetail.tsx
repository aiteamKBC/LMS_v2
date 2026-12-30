import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { Link } from 'react-router-dom';
import {
  Bot,
  BookOpen,
  CalendarDays,
  Check,
  CircleHelp,
  ClipboardCheck,
  Clock3,
  Download,
  ExternalLink,
  FileText,
  History,
  ListChecks,
  PhoneCall,
  Play,
  UserRound,
  Users,
  Video,
  X,
  type LucideIcon,
} from 'lucide-react';
import type { HubEvidence } from './contracts';
import { readLearnerJson } from '@/api/learnerRead';
import type { LectureCall, Session, SessionAssessment, SessionDetailData } from './liveData';
import { useHubQuery } from './location';
import { dateLabel, rubrics } from './previewData';
import { Badge } from './ui';
import hub from './QualityHub.module.css';
import css from './SessionDetail.module.css';
import { ManagerReportAssessment, ManagerReportCriterion, ManagerReportEvidence, ManagerReportLayout, ManagerSupportingEvidence } from './ManagerReport';
import { ManagerTranscript } from './ManagerTranscript';
import { ManagerCallList } from './ManagerCallList';
import { ManagerMoments } from './ManagerMoments';

const tabs = [
  ['summary', 'Summary', FileText],
  ['calls', 'Calls', PhoneCall],
  ['moments', 'Recording & Moments', Video],
  ['transcript', 'Transcript', FileText],
  ['ai-report', 'AI Report', Bot],
  ['attendance', 'Attendance', Users],
  ['human-review', 'IQA Review', ClipboardCheck],
  ['history', 'History', History],
] as const;

type Props = { s: Session; info?: SessionDetailData };
const kindName = (s: Session) => (s.kind === 'PR' ? 'Progress Review' : 'Monthly Coaching Meeting');

export function Card({
  icon: Icon,
  title,
  description,
  tone = 'navy',
  side,
  children,
  criterion,
}: {
  icon: LucideIcon;
  title: ReactNode;
  description?: string;
  tone?: 'navy' | 'teal' | 'purple' | 'amber' | 'blue';
  side?: ReactNode;
  criterion?: string;
  children: ReactNode;
}) {
  return (
    <section className={css.card} data-tone={tone} data-criterion={criterion}>
      <header>
        <span className={css.icon}>
          <Icon size={16} />
        </span>
        <div>
          <h3>{title}</h3>
          {description && <p>{description}</p>}
        </div>
        {side && <div className={css.side}>{side}</div>}
      </header>
      <div className={css.content}>{children}</div>
    </section>
  );
}

function Fields({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className={css.fields}>
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value || <span className={css.muted}>Not available</span>}</dd>
        </div>
      ))}
    </dl>
  );
}

function Summary({ s, info }: Props) {
  const { href } = useHubQuery();
  const timing = s.answers
    .find((a) => a.id === s.kind.toLowerCase() + '.duration')
    ?.evidence.find((e) => e.id === 'actual');
  const [start, end] = timing?.text.split(' to ') ?? [];
  const time = (value?: string) =>
    value && !Number.isNaN(Date.parse(value))
      ? new Date(value).toLocaleString('en-GB', {
          timeZone: 'Europe/London',
          dateStyle: 'medium',
          timeStyle: 'short',
        })
      : undefined;
  const presence = (role: string) => {
    const records = info?.attendance?.filter((a) => a.sessionRole === role) ?? [];
    if (records.some((a) => a.attended ?? (a.seconds ?? 0) > 0))
      return <Badge tone="green">Yes · attended</Badge>;
    if (records.length && records.every((a) => a.status === 'absent'))
      return <Badge tone="amber">Recorded absent</Badge>;
    return 'Unconfirmed';
  };
  return (
    <div className={`${css.grid} ${css.summaryGrid}`}>
      <Card icon={UserRound} title="Learner & Contacts">
        <Fields
          rows={[
            ['Learner name', s.learner],
            ['Learner email', info?.learnerEmail],
            ['Current roster status', s.active ? 'Active' : undefined],
            ['LMS booking', s.matched ? 'Verified' : 'Unverified'],
            ['Coach', s.coach],
            ['Manager name', info?.manager],
            ['Manager email', info?.managerEmail],
          ]}
        />
      </Card>
      <Card icon={BookOpen} title="Programme & Session" tone="blue">
        <Fields
          rows={[
            ['Programme', s.programme],
            ['Cohort', info?.cohort],
            ['Session type', <Badge>{kindName(s)}</Badge>],
            ['Source status', info?.status],
            ['IQA reviewer', info?.assigned === false ? 'Not assigned' : info?.reviewer],
            ['IQA review', <Link to={href({ detail: 'human-review' })}>View checklist</Link>],
          ]}
        />
      </Card>
      <Card icon={CalendarDays} title="Dates & Timing" tone="amber">
        <Fields
          rows={[
            ['Session date', dateLabel(s.date)],
            ['Planned date', info?.planned && dateLabel(info.planned)],
            ['Completion recorded', info?.completed && dateLabel(info.completed)],
            ['Meeting subject', info?.subject],
            ['Actual start', time(info?.actualStart ?? start)],
            ['Actual end', time(info?.actualEnd ?? end)],
            ['Time zone', 'UK'],
          ]}
        />
      </Card>
      <Card icon={Users} title="Attendance & Evidence" tone="teal">
        <Fields
          rows={[
            ['Learner attendance', presence('Learner')],
            ['Manager attendance', presence('Manager')],
            ['Transcript', s.transcript ? <Badge tone="green">Synced</Badge> : 'Unavailable'],
            ['New Criteria', <Link to={href({ detail: 'ai-report' })}>{s.state}</Link>],
            [
              'Old Criteria',
              s.old ? <Badge tone={s.old.rag || 'neutral'}>Original report</Badge> : undefined,
            ],
            ['Participants', <Link to={href({ detail: 'attendance' })}>View attendance</Link>],
          ]}
        />
      </Card>
      {!!info?.feedback?.length && (
        <div className={css.feedback}>
          <Card icon={ClipboardCheck} title="Learner feedback · LMS" tone="purple">
            {info.satisfaction?.map((item) => (
              <p key={item.question}>{item.question} <strong>{item.answer}</strong></p>
            ))}
            <details>
              <summary>View all form answers ({info.feedback.length})</summary>
              {info.feedback.map((item, index) => (
                <p key={index}>{item.question} <strong>{item.answer}</strong></p>
              ))}
            </details>
          </Card>
        </div>
      )}
    </div>
  );
}

function AttendanceStatus({ status }: { status: string }) {
  const state = status.trim().toLowerCase();
  const known = state === 'attended' || state === 'absent' || state === 'pending';
  const Icon = state === 'attended' ? Check : state === 'absent' ? X : state === 'pending' ? Clock3 : CircleHelp;
  const label = state === 'attended' ? 'Attended' : state === 'absent' ? 'Absent' : state === 'pending' ? 'Awaiting report' : 'Unconfirmed';
  return <div className={css.attendanceOutcome}>
    <span className={css.attendanceStatus} data-attendance={known ? state : 'unconfirmed'}>
      <Icon size={17} strokeWidth={2.5} aria-hidden="true" />{label}
    </span>
    {!known && status && <small>Source: {status}</small>}
  </div>;
}

function Attendance({ s, info, manager }: Props & { manager: boolean }) {
  const roles = ['Learner', 'Manager', 'Coach'];
  const roster = [s.learner, info?.manager, s.coach];
  const participants = info?.attendance ?? [];
  const missing = roles.filter((role) => !participants.some((p) => p.sessionRole === role));
  return (
    <Card icon={Users} title="Recorded meeting attendance" tone="teal"
      description={manager ? 'See who attended, their role and time in the meeting.' : undefined}>
      <div className={manager ? css.attendanceTableWrap : css.scroll}>
        <table className={`${css.table}${manager ? ' ' + css.attendanceTable : ''}`} aria-label="Recorded meeting attendance">
          <thead>
            <tr>
              {['Participant', 'Session role', 'Teams role', 'Time attended', manager ? 'Attendance' : 'Source status'].map((h) => (
                <th key={h} scope="col">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {participants.map((p, i) => (
              <tr key={i}>
                <td data-label="Participant">{manager ? <div className={css.attendancePerson}>
                  <span className={css.attendanceAvatar}><UserRound size={18} aria-hidden="true" /></span>
                  <strong>{p.name}</strong>
                </div> : p.name}</td>
                <td data-label="Session role">
                  <Badge>{p.sessionRole || 'Unverified'}</Badge>
                </td>
                <td data-label="Teams role">{p.meetingRole || '—'}</td>
                <td data-label="Time attended">
                  {p.seconds == null ? '—' : Math.floor(p.seconds / 60) + ' min ' + (p.seconds % 60) + ' sec'}
                </td>
                <td data-label={manager ? 'Attendance' : 'Source status'}>{manager ? <AttendanceStatus status={p.status} /> : p.status}</td>
              </tr>
            ))}
            {!participants.length && (
              <tr>
                <td colSpan={5} className={css.muted}>
                  {info?.attendance
                    ? 'No attendance records for this session.'
                    : 'Participant records are not available in this view yet.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {!!missing.length && (
        <div className={css.roster}>
          <strong>Session contacts</strong>
          <p className={css.muted}>These roles do not confirm attendance.</p>
          <Fields rows={missing.map((role) => [role, roster[roles.indexOf(role)]])} />
        </div>
      )}
    </Card>
  );
}

export function SessionCalls({ calls, lecture = false, retryCalls, manager = false }: {
  calls: SessionDetailData['calls'] | LectureCall[] | null;
  lecture?: boolean;
  retryCalls?: () => void;
  manager?: boolean;
}) {
  const { params } = useHubQuery();
  const queue = (params.get('mode') === 'team' ? '?mode=team&page=calls' : '?mode=manager&page=reports&tab=calls')
    + (lecture ? '&lectureCalls=1' : '');
  return (
    <Card
      icon={PhoneCall}
      title={lecture ? 'Call centre calls for this lecture' : 'Call centre calls for this review'}
      tone="purple"
      description={lecture ? 'Verified attendance follow-ups. A call can cover more than one lecture.'
        : 'Only calls linked to this review or meeting are shown.'}
    >
      {calls?.length ? (
        manager && !lecture ? <ManagerCallList calls={calls} queue={queue} /> : calls.map((c) => (
          <article key={c.id} className={css.item}>
            <div className={css.row}>
              <strong>{c.employee}</strong>
              <Badge tone={c.answered ? 'green' : 'neutral'}>
                {c.answered ? 'Answered' : 'Not answered'}
              </Badge>
            </div>
            <p>
              {/^\d{4}-\d{2}-\d{2}$/.test(c.date) ? dateLabel(c.date) : c.date || 'Date unavailable'}{' '}
              {c.time && `· ${c.time} UK `}· {c.duration}
            </p>
            <div className={css.badges}>
              <Badge>{lecture ? 'Verified attendance link' : 'Verified review / meeting link'}</Badge>
              {'lectures' in c && c.lectures.length > 1 && <Badge>{c.lectures.length} lectures</Badge>}
            </div>
            {'recordings' in c && c.recordings.map((duration, index) => (
              <div key={index} className={css.note}>
                <strong>
                  Recording {index + 1}{duration && ` · ${duration}`}
                </strong>
                <Playback label="Play recording" />
              </div>
            ))}
            <Link
              className={css.inline}
              to={queue + '&record=' + encodeURIComponent(c.id)}
            >
              Open call review <ExternalLink size={15} />
            </Link>
          </article>
        ))
      ) : (
        <p className={css.muted} role="status">
          {lecture ? (calls === undefined ? 'Checking call links…'
            : calls === null ? <>Call links unavailable. <button type="button" className={css.switcher} onClick={retryCalls}>Retry calls</button></>
            : 'No verified calls linked to this lecture.') : calls
            ? 'No calls linked to this review.'
            : 'Linked call details are not available in this view yet.'}
        </p>
      )}
    </Card>
  );
}

function Playback({ label }: { label: string }) {
  return (
    <div className={css.play}>
      <button type="button" disabled>
        <Play size={14} />
        {label}
      </button>
      <small>Playback is not connected yet.</small>
    </div>
  );
}

function excerpts(s: Session, info?: SessionDetailData) {
  const source = info?.transcript ?? [...s.answers, ...(s.ksbs ?? [])].flatMap((a) => a.evidence);
  const cues = source.filter((e) => e.sessionId === s.id && e.timestamp);
  return Array.from(new Map(cues.map((e) => [e.id, e])).values()).sort((a, b) =>
    (a.timestamp || '').localeCompare(b.timestamp || ''),
  );
}

function Transcript({ s, info, selected, manager }: Props & { selected?: string; manager: boolean }) {
  const [query, setQuery] = useState('');
  const target = useRef<HTMLElement>(null);
  const cues = excerpts(s, info);
  const results = cues.filter((e) =>
    [e.speaker, e.text, e.timestamp].join(' ').toLowerCase().includes(query.trim().toLowerCase()),
  );
  useEffect(() => {
    target.current?.scrollIntoView?.({ block: 'center' });
  }, [selected]);
  return (
    <Card
      icon={FileText}
      title="Meeting transcript"
      description={
        info?.transcript ? undefined : 'Only time-stamped excerpts cited in this report are available here.'
      }
    >
      {manager ? <ManagerTranscript cues={cues} results={results} query={query} onQueryChange={setQuery}
        selected={selected} selectedRef={target} /> : <><input
        className={css.search}
        type="search"
        aria-label="Search transcript"
        placeholder="Search transcript…"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      <div className={css.cues}>
        {results.map((e) => (
          <article
            className={css.item}
            key={e.id}
            ref={selected === e.id ? target : undefined}
            data-selected={selected === e.id}
          >
            <strong>
              {e.speaker || 'Speaker unavailable'} · {e.timestamp}
            </strong>
            <p>{e.text}</p>
          </article>
        ))}
        {!results.length && (
          <p role="status">
            {cues.length ? 'No matching passages.' : 'No transcript passages available in this report.'}
          </p>
        )}
      </div></>}
    </Card>
  );
}

function Evidence({ e, jump }: { e: HubEvidence; jump?: () => void }) {
  return (
    <blockquote className={css.quote}>
      <p>{e.text}</p>
      <small>{[e.speaker, e.timestamp || 'Time not recorded'].filter(Boolean).join(' · ')}</small>
      {jump && (
        <button type="button" onClick={jump}>
          Transcript
        </button>
      )}
    </blockquote>
  );
}

function Moments({ s, info, manager, jump }: Props & { manager: boolean; jump: (id: string) => void }) {
  const [negative, setNegative] = useState(false);
  const criteria = s.answers.filter((a) => !negative || a.rag === 'red');
  if (manager) return <ManagerMoments session={s} cues={excerpts(s, info)} hasTranscript={!!info?.transcript} jump={jump} />;
  return (
    <>
      <div className={css.item}>
        <strong>Meeting evidence & potential concerns</strong>
        <p className={css.muted}>Check the original words and context before making a judgement.</p>
      </div>
      <div className={css.grid}>
        <Card
          icon={Video}
          title="Meeting recording"
          tone="blue"
          description="Use the transcript links to inspect cited moments."
        >
          <Playback label="Play meeting recording" />
        </Card>
        <div>
          <div className={css.nav}>
            {[false, true].map((v) => (
              <button
                key={String(v)}
                type="button"
                aria-pressed={negative === v}
                onClick={() => setNegative(v)}
              >
                {v ? 'Negative moments' : 'Criteria moments'}
              </button>
            ))}
          </div>
          <div className={css.cues}>
            {negative && (
              <p className={css.muted}>
                Red criteria only. Missing evidence does not establish a negative incident.
              </p>
            )}
            {criteria.map((a) => (
              <article key={a.id} className={css.item}>
                <div className={css.row}>
                  <strong>{a.label || rubrics[s.kind].criteria.find((c) => c.id === a.id)?.label}</strong>
                  <Badge tone={a.rag}>{a.status}</Badge>
                </div>
                {a.evidence.some((e) => e.timestamp) ? (
                  a.evidence
                    .filter((e) => e.timestamp)
                    .map((e) => <Evidence key={e.id} e={e} jump={() => jump(e.id)} />)
                ) : (
                  <p className={css.muted}>No time-stamped passage for this criterion.</p>
                )}
              </article>
            ))}
            {!criteria.length && <p>No matching criteria in this report.</p>}
          </div>
        </div>
      </div>
    </>
  );
}

function AIReport({ s, info, start, manager }: Props & { start: string; manager: boolean }) {
  const { params } = useHubQuery();
  const [old, setOld] = useState(Boolean(s.old) && (params.get('criteria') === 'old' || s.date < start));
  const original = old ? s.old : null;
  return (
    <>
      <Card
        icon={Bot}
        title={original ? 'Original AI report' : 'New Criteria · AI suggestions'}
        description="Read-only source assessment. Human decisions are recorded separately."
        side={
          s.old &&
          s.date >= start && (
            <button className={css.switcher} type="button" onClick={() => setOld(!old)}>
              {old ? 'View New Criteria' : 'View Old Criteria'}
            </button>
          )
        }
      >
        <div className={css.badges}>
          {original ? (
            <>
              <Badge>Old Criteria</Badge>
              <Badge tone={original.rag || 'neutral'}>{original.rag || 'No rating'}</Badge>
              {original.score != null && <Badge>AI rating {original.score} / 5</Badge>}
              {original.version}
            </>
          ) : (
            <>
              <Badge>{s.state}</Badge>
              <Badge>{s.answers.length} criteria assessed</Badge>
              {!manager && <>{s.version} · {s.programmeVersion || s.programme}</>}
            </>
          )}
        </div>
        {manager && !original && <details className={css.reportVersions}>
          <summary>Assessment details</summary>
          <dl><div><dt>Criteria version</dt><dd>{s.version || 'Not supplied'}</dd></div>
            <div><dt>Programme version</dt><dd>{s.programmeVersion || s.programme || 'Not supplied'}</dd></div></dl>
        </details>}
        {!original && !s.answers.length && (
          <p className={css.note}>No verified AI answers. The original assessment remains separate.</p>
        )}
      </Card>

      <ManagerReportLayout session={s} enabled={manager && !original}>
      {original
        ? original.metrics.map(([label, rating], i) => (
            <Card
              criterion={label}
              key={i}
              icon={ClipboardCheck}
              title={label}
              tone="blue"
              side={<Badge tone={rating || 'neutral'}>{rating || 'No rating'}</Badge>}
            >
              <p className={css.muted}>Old Criteria · Original criterion rating</p>
            </Card>
          ))
        : rubrics[s.kind].criteria.map((c, i) => {
            const a = s.answers.find((v) => v.id === c.id);
            const form = c.id === 'mcm.satisfaction'
              ? [...(a?.evidence ?? []), a?.reviewedForm].find(
                  (e) => e?.sessionId === s.id && e.id === 'F1' && e.sourceReference.startsWith('lms-review:'),
                )
              : undefined;
            const evidence = a?.evidence.filter(e => e.sessionId === s.id && e !== form) ?? [];
            const satisfaction = c.id === 'mcm.satisfaction' && (
              <div className={css.note}>
                <strong>Learner satisfaction form · LMS</strong>
                {form ? (
                  <>
                    <p>{form.text}</p>
                    <p className={css.muted}>Reviewed in this assessment · Written response for this meeting</p>
                  </>
                ) : info?.satisfaction?.length ? (
                  <>
                    {info.satisfaction.map((r, j) => (
                      <p key={j}>{r.question} <strong>{r.answer}</strong></p>
                    ))}
                    <p className={css.muted}>{a ? 'This saved rating does not include the linked form response.' : 'Available for assessment.'}</p>
                  </>
                ) : (
                  <p>
                    Form answers are not available in this view. Missing evidence does not mean the
                    learner was dissatisfied.
                  </p>
                )}
              </div>
            );
            const body = <>
                {a && (
                  <>
                    {manager ? <ManagerReportAssessment answer={a} /> : <p>{a.explanation}</p>}
                    {manager ? <ManagerSupportingEvidence count={evidence.length + Number(Boolean(form))}>
                      {evidence.some(e => e.timestamp) && <p className={css.sourceReferenceNote}>Original excerpts cited in this assessment.</p>}
                      {evidence.map(e => <ManagerReportEvidence key={e.id} evidence={e} />)}
                      {form && satisfaction}
                      {!evidence.length && !form && <p className={css.muted}>No supporting evidence is attached to this saved rating.</p>}
                    </ManagerSupportingEvidence> : evidence.map(e => <Evidence key={e.id} e={e} />)}
                    {!manager && a.limitations.map((v, j) => (
                      <p key={j} className={css.muted}>
                        {v}
                      </p>
                    ))}
                  </>
                )}
                {manager && !a && <p className={css.muted}>No saved AI assessment is available for this criterion.</p>}
                {(!manager || !form) && satisfaction}
                <details className={manager ? css.reportGuidance : undefined}>
                  <summary>Evidence guidance</summary>
                  <p>{c.evidenceInstructions}</p>
                </details>
              </>;
            return manager ? <ManagerReportCriterion key={c.id} criterion={c} index={i} answer={a}>{body}</ManagerReportCriterion>
              : <Card criterion={c.id} key={c.id} icon={ClipboardCheck} title={i + 1 + '. ' + c.label} tone="blue"
                  side={a && <Badge tone={a.rag}>{a.score} / 5 · {a.status}</Badge>}>{body}</Card>;
          })}
      </ManagerReportLayout>

      {!original && !!s.ksbs?.length && (
        <Card title="KSB suggestions" description="No formal sign-off" icon={ListChecks}>
          {s.ksbs.map((k) => (
            <article className={css.item} key={k.id}>
              <strong>
                {k.code} · {k.status}
              </strong>
              <p>{k.explanation}</p>
              {k.evidence.map((e) => (
                <Evidence key={e.id} e={e} />
              ))}
            </article>
          ))}
        </Card>
      )}
    </>
  );
}

function Review({ s, info }: Props) {
  return (
    <Card
      icon={ClipboardCheck}
      title={kindName(s) + ' checklist'}
      tone="teal"
      description={
        'Read-only · ' + (info?.reviewer ? 'Assigned to ' + info.reviewer : 'Reviewer unavailable')
      }
    >
      <p className={css.note}>
        New Criteria reference only. Human ratings and sign-off are not connected in this view.
      </p>
      <label>
        Session context
        <textarea readOnly placeholder="Purpose, learner circumstances and evidence reviewed" />
      </label>
      {rubrics[s.kind].criteria.map((c, i) => (
        <fieldset className={css.item} disabled key={c.id}>
          <legend>
            {i + 1}. {c.label}
          </legend>
          <div className={css.options}>
            {['Gold', 'Green', 'Amber', 'Red', 'N/A'].map((t) => (
              <label key={t}>
                <input type="radio" name={c.id} />
                <span className={css.ratingWord} data-rating={t.toLowerCase()}>{t}</span>
              </label>
            ))}
          </div>
          <details>
            <summary>Reference criteria · Evidence guidance</summary>
            <p>{c.evidenceInstructions}</p>
            {Object.entries(c.descriptors).map(([k, v]) => (
              <p key={k}>
                <strong className={css.ratingWord} data-rating={k.toLowerCase()}>{k}</strong> {v}
              </p>
            ))}
          </details>
          <label>
            Evidence observed and impact on the learner
            <textarea readOnly placeholder="Recording time, quote or evidence reference" />
          </label>
        </fieldset>
      ))}
    </Card>
  );
}

function SessionHistory({ info }: Props) {
  const groups = [
    ['review', 'Review history'],
    ['assignment', 'Assignment history'],
    ['signed', 'Signed versions'],
  ] as const;
  return (
    <>
      {groups.map(([key, title]) => {
        const rows = info?.history?.filter((r) => r.type === key);
        return (
          <Card
            title={title}
            key={key}
            icon={key === 'signed' ? ClipboardCheck : History}
            tone={key === 'signed' ? 'teal' : 'navy'}
          >
            {rows?.length ? (
              rows.map((r, i) => (
                <article className={css.item} key={i}>
                  {r.text}
                  <p className={css.muted}>{r.date}</p>
                </article>
              ))
            ) : (
              <p className={css.muted}>
                {rows ? 'No entries recorded.' : 'History is not available in this view yet.'}
              </p>
            )}
          </Card>
        );
      })}
      <small>Historical IQA records are kept separately from current reviews.</small>
    </>
  );
}

export function SessionDetail({
  session: s,
  updateAssessment,
  start,
  dialog,
  close,
  manager = false,
}: {
  session: Session;
  updateAssessment: (id: string, assessment: SessionAssessment) => void;
  start: string;
  dialog: RefObject<HTMLDialogElement | null>;
  close: () => void;
  manager?: boolean;
}) {
  const { params, href, update } = useHubQuery();
  const active = tabs.find(([key]) => key === params.get('detail'))?.[0] || 'summary';
  const [loaded, setLoaded] = useState<SessionDetailData | null>();
  const fetchDetail = s.matched && s.detailAvailable && !s.detail;
  const [refresh, setRefresh] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const reportOpen = active === 'ai-report';
  useEffect(() => {
    if (!fetchDetail) return;
    const controller = new AbortController();
    const { signal } = controller;
    let reading = false;
    async function read() {
      if (reading || signal.aborted) return;
      reading = true;
      setRefreshing(true);
      try {
        const options = { signal, cache: 'no-store' as const };
        const result = await readLearnerJson<SessionDetailData>(
          '/coach_api/qms/hub/session/?id=' + encodeURIComponent(s.id), options,
        );
        if (result?.sessionId !== s.id) throw new Error('Session mismatch');
        let assessment = result.assessment;
        // Older API processes return the written form without the saved assessment.
        if (!assessment && result.satisfaction?.length) {
          const latest = await readLearnerJson<{ sessions: Session[] }>('/coach_api/qms/hub/sessions/', options);
          assessment = latest.sessions.find((row) => row.id === s.id);
          if (!assessment) throw new Error('Assessment unavailable');
        }
        if (signal.aborted) return;
        if (assessment) updateAssessment(s.id, assessment);
        setLoaded(result);
      } catch {
        if (!signal.aborted) setLoaded(null);
      } finally {
        reading = false;
        if (!signal.aborted) setRefreshing(false);
      }
    }
    void read();
    if (reportOpen) window.addEventListener('focus', read);
    return () => {
      controller.abort();
      window.removeEventListener('focus', read);
    };
  }, [fetchDetail, s.id, updateAssessment, refresh, reportOpen]);
  const detail = s.detail ?? (fetchDetail ? loaded : undefined);
  const info = detail?.sessionId === s.id ? detail : undefined;
  const pending = fetchDetail && loaded === undefined;
  const [selected, setSelected] = useState<string>();
  const nav = useRef<HTMLElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const criterion = params.get('criterion');

  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      // The manager transcript scrolls with the report body; keep a cited passage in view.
      if (content.current && !(manager && active === 'transcript' && selected)) content.current.scrollTop = 0;
      const current = nav.current?.querySelector<HTMLElement>('[aria-current]');
      if (current && nav.current)
        nav.current.scrollLeft = current.offsetLeft - (nav.current.clientWidth - current.offsetWidth) / 2;
      if (criterion && active === 'ai-report' && dialog.current) {
        const card = Array.from(dialog.current.querySelectorAll<HTMLElement>('[data-criterion]')).find(
          (el) => el.dataset.criterion === criterion,
        );
        card?.scrollIntoView?.({ block: manager ? 'start' : 'center' });
        if (card) card.dataset.target = 'true';
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [active, dialog, criterion, pending, manager, selected]);
  return (
    <dialog
      className={`${hub.dialog} ${css.dialog}${manager ? ' ' + css.managerDialog : ''}`}
      ref={dialog}
      aria-labelledby="report-title"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <header className={css.head}>
        <h2 id="report-title">{s.learner || 'Session details'}</h2>
        <button type="button" className={css.close} aria-label="Close record" onClick={close}>
          <X size={19} />
        </button>
        <p>
          {info?.subject || kindName(s) + ' · ' + dateLabel(s.date)} · Coach: {s.coach || 'Unknown'}
        </p>
        <div className={css.row}>
          <div className={css.badges}>
            <Badge>{kindName(s)}</Badge>
            <Badge>
              {manager && info?.status ? info.status.replaceAll('-', ' ').replaceAll('_', ' ')
                : info?.status || (s.old && params.get('criteria') === 'old' ? 'Original report' : s.state)}
            </Badge>
            {s.programme}
          </div>
          {reportOpen && fetchDetail && (
            <button type="button" className={css.switcher} onClick={() => setRefresh((n) => n + 1)} disabled={refreshing}>
              {refreshing ? 'Checking report…' : 'Refresh report'}
            </button>
          )}
          <button
            type="button"
            className={css.print}
            title="Print this tab or save it as PDF"
            onClick={() => window.print()}
          >
            <Download size={16} />
            Export PDF
          </button>
        </div>
      </header>
      <nav ref={nav} aria-label="Session details" className={css.nav}>
        {tabs.map(([key, label, Icon]) => (
          <Link
            key={key}
            to={href({ detail: key, criterion: null })}
            aria-current={key === active ? 'page' : undefined}
          >
            <Icon size={15} />
            {label}
          </Link>
        ))}
      </nav>
      <div ref={content} className={css.body} role="region" aria-label="Session content" tabIndex={0}>
        {pending && <p role="status">Loading LMS session details…</p>}
        {fetchDetail && loaded === null && (
          <p role="alert">LMS session details could not be verified. {reportOpen ? 'Refresh the report to retry.' : 'Reopen the session to retry.'}</p>
        )}
        {!pending && active === 'summary' && <Summary s={s} info={info} />}
        {!pending && active === 'attendance' && <Attendance s={s} info={info} manager={manager} />}
        {!pending && active === 'calls' && <SessionCalls calls={info?.calls} manager={manager} />}
        {active === 'moments' && (
          <Moments
            s={s}
            info={info}
            manager={manager}
            jump={(id) => {
              setSelected(id);
              update({ detail: 'transcript' });
            }}
          />
        )}
        {active === 'transcript' && <Transcript s={s} info={info} selected={selected} manager={manager} />}
        {reportOpen && !pending && loaded !== null && <AIReport s={s} info={info} start={start} manager={manager} />}
        {active === 'human-review' && <Review s={s} info={info} />}
        {active === 'history' && <SessionHistory s={s} info={info} />}
      </div>
    </dialog>
  );
}
