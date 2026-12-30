import { useState } from 'react';
import { LiveContext, distinct } from './liveData';
import { useContext } from 'react';
import { Link } from 'react-router-dom';
import {
  calls,
  percent,
  coaches,
  dateLabel,
  filteredCalls,
  filteredSessions,
  plans,
  PREVIEW_TODAY,
  reviewers,
  sessions,
  tickets,
} from './previewData';
import {
  Badge,
  DataTable,
  DateFilters,
  Empty,
  Filter,
  PageHeading,
  Panel,
  Progress,
  RecordLink,
  Refresh,
  ResetFilters,
  SearchFilter,
} from './ui';
import { useHubQuery } from './location';
import { UserRound, ChevronRight } from 'lucide-react';
import styles from './QualityHub.module.css';
import { TeamCallQueue } from './TeamCallQueue';

const sessionTabs = [
  ['overview', 'Overview'],
  ['coaches', 'Coaches'],
  ['reports', 'Reports'],
  ['linked', 'Linked calls'],
  ['team', 'Team performance'],
  ['outstanding', 'Outstanding'],
  ['findings', 'Findings'],
  ['tickets', 'Tickets'],
  ['plans', 'Action plans'],
];
export function SessionWorkspace({ team = false }: { team?: boolean }) {
  const { params, href } = useHubQuery();
  const sub = sessionTabs.find(([id]) => id === params.get('sub'))?.[0] || 'overview';
  const rows = filteredSessions(params);
  return (
    <>
      {team && (
        <PageHeading
          title="Session IQA"
          description="Review session evidence, monitor coverage and follow up quality findings."
          period={false}
        />
      )}
      <nav className={styles.tabNav} aria-label="Session IQA sections">
        {sessionTabs.map(([id, label]) => (
          <Link key={id} to={href({ sub: id, record: null })} aria-current={sub === id ? 'page' : undefined}>
            {label}
          </Link>
        ))}
      </nav>
      {sub === 'overview' ? (
        <SessionOverview rows={rows} />
      ) : sub === 'coaches' ? (
        <CoachAllocations />
      ) : sub === 'team' ? (
        <TeamPerformance />
      ) : sub === 'linked' ? (
        <CallQueue embedded />
      ) : sub === 'findings' ? (
        <Findings />
      ) : sub === 'tickets' ? (
        <TicketList />
      ) : sub === 'plans' ? (
        <PlanList />
      ) : (
        <>
          <div className={styles.filters}>
            <SearchFilter />
            <Filter name="kind" label="Session type" all="PR and MCM" options={['PR', 'MCM']} />
            <Filter name="coach" label="Coach" all="All coaches" options={coaches} />
            <Filter name="reviewer" label="Reviewer" all="All reviewers" options={reviewers} />
            <Filter
              name="review"
              label="Human review"
              all="Any status"
              options={['Not started', 'In progress', 'Signed']}
            />
            <DateFilters />
            <ResetFilters />
          </div>
          <SessionList
            rows={
              sub === 'outstanding'
                ? rows.filter((row) => row.state === 'Completed' && row.review !== 'Signed')
                : rows
            }
          />
        </>
      )}
    </>
  );
}
function SessionList({ rows }: { rows: typeof sessions }) {
  return (
    <Panel
      title={`${rows.length} sessions`}
      description="UK session dates · AI suggestions and human reviews are shown separately"
    >
      {rows.length ? (
        <DataTable
          headers={['Learner / programme', 'Session', 'Coach', 'AI report', 'Human review', 'Reviewer']}
        >
          {rows.map((row) => (
            <tr key={row.id}>
              <td>
                <RecordLink id={row.id}>{row.learner}</RecordLink>
                <small>{row.programme}</small>
              </td>
              <td>
                <Badge>{row.kind}</Badge>
                <small>{dateLabel(row.date)}</small>
              </td>
              <td>{row.coach}</td>
              <td>
                <Badge tone={row.state === 'Completed' ? row.rag : 'neutral'}>
                  {row.state === 'Completed' ? `${row.rag} · ${row.score}/5` : row.state}
                </Badge>
              </td>
              <td>
                <Badge tone={row.review === 'Signed' ? 'green' : 'neutral'}>{row.review}</Badge>
              </td>
              <td>{row.reviewer}</td>
            </tr>
          ))}
        </DataTable>
      ) : (
        <Empty />
      )}
    </Panel>
  );
}
function CoachAllocations() {
  const [allocations, setAllocations] = useState<Record<string, string>>({});
  const { href } = useHubQuery();
  return (
    <Panel
      title="Coach allocations"
      description="Try the allocation controls. Changes are held in this preview only and reset when you leave this section."
    >
      <DataTable headers={['Coach', 'Sessions', 'PR reviewer', 'MCM reviewer', 'Reports']}>
        {coaches.map((coach) => (
          <tr key={coach}>
            <td>{coach}</td>
            <td>{sessions.filter((row) => row.coach === coach).length}</td>
            {['PR', 'MCM'].map((kind) => (
              <td key={kind}>
                <select
                  aria-label={`${coach} ${kind} reviewer`}
                  value={
                    allocations[`${coach}-${kind}`] ?? reviewers[coaches.indexOf(coach) % reviewers.length]
                  }
                  onChange={(event) =>
                    setAllocations((current) => ({ ...current, [`${coach}-${kind}`]: event.target.value }))
                  }
                >
                  <option value="">Unallocated</option>
                  {reviewers.map((name) => (
                    <option key={name}>{name}</option>
                  ))}
                </select>
              </td>
            ))}
            <td>
              <Link to={href({ sub: 'reports', coach })}>View reports →</Link>
            </td>
          </tr>
        ))}
      </DataTable>
    </Panel>
  );
}
function SessionOverview({ rows }: { rows: typeof sessions }) {
  const { params, href } = useHubQuery();
  const rolling = !params.get('window');
  const visible = rows.filter(
    (row) => !rolling || row.date >= (row.kind === 'PR' ? '2026-09-16' : '2026-11-16'),
  );
  const eligible = visible.filter((row) => row.state === 'Completed');
  const signed = eligible.filter((row) => row.review === 'Signed');
  const historical = rows.filter((row) => row.state === 'Completed' && row.review !== 'Signed');
  const stats = [
    ['Learners in view', new Set(visible.map((row) => row.learner)).size],
    ['Sessions', visible.length],
    ['AI reports', eligible.length],
    ['Eligible for IQA', eligible.length],
    ['Signed IQA', signed.length],
    ['Remaining', eligible.length - signed.length],
    ['Completion', percent(signed.length, eligible.length)],
  ];
  return (
    <>
      <div className={styles.scopeBar}>
        <Badge tone="green">Session scope: Active learners only</Badge>
        <Filter
          name="window"
          label="Period"
          all="Default · PR 3 months / MCM 1 month"
          options={[['all', 'All time']]}
        />
        <Filter name="coach" label="Coach activity" all="All coaches" options={coaches} />
        <span>UK calendar dates · Source dates are labelled in each session</span>
      </div>
      <div className={styles.quickStats}>
        {stats.map(([title, value]) => (
          <div key={title}>
            <span>{title}</span>
            <strong>{value}</strong>
          </div>
        ))}
      </div>
      <p className={styles.muted}>
        No AI report: {visible.length - eligible.length} · AI pending:{' '}
        {visible.filter((r) => r.state === 'Queued').length} · AI failed:{' '}
        {visible.filter((r) => r.state === 'Failed').length}. These sessions stay visible and do not count
        toward required IQA.
      </p>
      <div className={styles.workCards}>
        <Panel icon="check" title="Outstanding work">
          <div>
            <strong>{historical.length}</strong>
            <p>
              All historical unfinished eligible reports ·{' '}
              {historical.filter((row) => !visible.includes(row)).length} outside the selected window
            </p>
            <Link className={styles.secondaryButton} to={href({ sub: 'outstanding' })}>
              Open outstanding
            </Link>
          </div>
        </Panel>
        {(['PR', 'MCM'] as const).map((kind) => {
          const total = eligible.filter((row) => row.kind === kind).length;
          const done = signed.filter((row) => row.kind === kind).length;
          return (
            <Panel
              icon="chart"
              key={kind}
              title={kind === 'PR' ? 'Progress Review' : 'Monthly Coaching Meeting'}
            >
              <div>
                <strong>{percent(done, total)}</strong>
                <p>
                  {done} signed / {total} eligible
                </p>
                <p>
                  {rolling
                    ? (kind === 'PR' ? '2026-09-16' : '2026-11-16') + ' → ' + PREVIEW_TODAY
                    : 'All time'}
                </p>
              </div>
            </Panel>
          );
        })}
      </div>
      <TeamPerformance source={eligible} />
    </>
  );
}
function TeamPerformance({ source = sessions }: { source?: typeof sessions }) {
  const { href } = useHubQuery();
  return (
    <Panel
      icon="users"
      title="Reviewer workload & completion"
      description="Corrections and findings describe review activity. Only current signed assessments count as completed."
    >
      <div className={styles.reviewerGrid}>
        {reviewers.map((name) => {
          const rows = source.filter((row) => row.reviewer === name && row.state === 'Completed');
          const signed = rows.filter((row) => row.review === 'Signed').length;
          const coachCount = (kind?: string) =>
            new Set(rows.filter((row) => !kind || row.kind === kind).map((row) => row.coach)).size;
          return (
            <article key={name}>
              <div>
                <strong>{name}</strong>
                <span>{rows.length} required reviews</span>
              </div>
              <Progress value={signed} total={rows.length} label={name + ' signed reviews'} />
              <p>
                {coachCount()} coaches · PR {coachCount('PR')} · MCM {coachCount('MCM')}
              </p>
              <div className={styles.buttonRow}>
                {[
                  ['Coaches', 'coaches'],
                  ['Pending', 'reports', 'Not started'],
                  ['Completed', 'reports', 'Signed'],
                  ['Outstanding', 'outstanding'],
                  ['Findings', 'findings'],
                  ['Tickets', 'tickets'],
                ].map(([title, sub, review]) => (
                  <Link key={title} to={href({ sub, reviewer: name, review: review ?? null })}>
                    {title}
                  </Link>
                ))}
              </div>
            </article>
          );
        })}
      </div>
    </Panel>
  );
}

export function CallQueue({ embedded = false }: { embedded?: boolean }) {
  const { params, update, href } = useHubQuery();
  const live = useContext(LiveContext);
  const records = live?.calls ?? calls;
  const employees = live ? distinct(records.map((c) => c.employee)) : coaches;
  const links = live?.lectureLinks;
  const lecturesOnly = !!live && params.get('lectureCalls') === '1';
  const rows = filteredCalls(params, records).filter(row => !lecturesOnly || links?.byCall.has(row.id));
  if (embedded || params.get('mode') === 'team') {
    return <TeamCallQueue records={records} rows={rows} employees={employees} lecturesOnly={lecturesOnly} />;
  }
  return (
    <>
      {!embedded && (
        <PageHeading
          title="Engagement calls · review queue"
          description="Calls matched to an Engagement agent, newest first. Unanswered calls are not assessable."
          period={false}
        />
      )}
      <div className={styles.queueHeading}>
        <h3>Engagement employees</h3>
        <span>
          <b>{records.length} matched calls</b> · {records.filter((row) => row.answered).length} answered ·{' '}
          {employees.length} matched employees · All time
        </span>
      </div>
      <div className={styles.employeeGrid}>
        {employees.map((name, i) => {
          const selected = records.filter((row) => row.employee === name);
          const answered = selected.filter((row) => row.answered);
          const bad = live
            ? live.calls.filter((row) => row.employee === name).flatMap((row) => row.recordings)
                .filter((recording) => recording.rating === 'Bad').length
            : selected.filter((row) => row.rating === 'Bad').length;
          const active = params.get('employee') === name;
          return (
            <button
              className={styles.employeeCard}
              key={name}
              onClick={() => update({ employee: active ? null : name })}
              aria-pressed={active}
            >
              <div>
                <span className={styles.panelIcon}>
                  <UserRound size={16} />
                </span>
                <div>
                  <strong>{name}</strong>
                  <small>{selected[0]?.line}</small>
                </div>
              </div>
              <span>
                <b>{selected.length}</b> matched calls · {answered.length} answered
              </span>
              <small>
                AI:{' '}
                {live
                  ? live.calls
                      .filter((c) => c.employee === name)
                      .flatMap((c) => c.recordings)
                      .filter((a) => a.rating && a.rating !== 'Not rated').length
                  : answered.filter((r) => r.rating !== 'Not rated').length}{' '}
                recordings rated {bad > 0 && <strong className={styles.negative}>· {bad} rated bad</strong>}
              </small>
              <small>Human: {selected.filter((r) => r.review === 'Signed').length} signed reviews</small>
            </button>
          );
        })}
      </div>
      <div className={styles.queueFilters}>
        <Filter name="employee" label="Employee" all="All employees" options={employees} />
        <Filter
          name="line"
          label="Telephone line"
          all="All lines"
          options={live ? distinct(records.map((c) => c.line)) : ['Line 01', 'Line 02', 'Line 03', 'Line 04']}
        />
        <Filter name="callReview" label="Human review" all="Any" options={['Not started', 'Signed']} />
        <Filter
          name="rating"
          label="AI analysis"
          all="Any"
          options={['Excellent', 'Good', 'Bad', 'Not rated']}
        />
        <Filter
          name="answered"
          label="Answered"
          all="All calls"
          options={[
            ['true', 'Answered'],
            ['false', 'Not answered'],
          ]}
        />
        <Filter
          name="transcript"
          label="Transcript"
          all="Any"
          options={[
            ['true', 'Ready'],
            ['false', 'Unavailable'],
          ]}
        />
        <DateFilters prefix="Call date" />
        {live && <label className={styles.lectureToggle}>
          <input type="checkbox" checked={lecturesOnly} disabled={!links && !lecturesOnly}
            onChange={event => update({ lectureCalls: event.target.checked ? '1' : null })} />
          Live Teaching only {links && '(' + records.filter(row => links.byCall.has(row.id)).length + ')'}
        </label>}
      </div>
      {live && !links && <p role="status" className={styles.muted}>
        {links === null ? 'Live Teaching links are unavailable. Refresh to try again.' : 'Checking Live Teaching links…'}
      </p>}
      <div className={styles.queueHeading}>
        <span>
          {lecturesOnly && !links ? 'Live Teaching' : <><strong>{rows.length} calls</strong> in the Engagement list</>} ·{' '}
          {live ? 'Matched calls' : 'Sample records'} · UK time
        </span>
        <div>
          <ResetFilters /> <Refresh />
        </div>
      </div>
      {lecturesOnly && !links ? null : rows.length ? (
        <div className={styles.callList}>
          {rows.map((row) => (
            <Link className={styles.callRow} key={row.id} to={href({ record: row.id, detail: 'summary' })}>
              <div>
                <strong>{row.date ? dateLabel(row.date) : 'Date unavailable'} {row.time}</strong> <Badge tone="blue">{row.line}</Badge>
                <Badge tone={row.answered ? 'green' : 'neutral'}>
                  {row.answered ? 'Answered' : 'Not answered'}
                </Badge>
                {links?.byCall.has(row.id) && <Badge tone="purple">Live Teaching · {links.byCall.get(row.id)?.length}</Badge>}
                <p>
                  {row.id} · {row.employee} · {row.duration}
                </p>
              </div>
              <div>
                {live
                  ? live.calls.find((c) => c.id === row.id)?.recordings.length + ' recordings '
                  : row.answered
                    ? 'Recording 1 '
                    : 'No recording '}
                <Badge tone={row.transcript ? 'green' : 'neutral'}>
                  {row.transcript ? 'Transcript ready' : 'No transcript'}
                </Badge>
                <Badge
                  tone={{ Excellent: 'green', Good: 'blue', Bad: 'red', 'Not rated': 'neutral' }[row.rating]}
                >
                  AI rating: {row.rating}
                </Badge>
              </div>
              <div>
                <Badge>Human review: {row.review}</Badge>
                <ChevronRight size={15} />
              </div>
            </Link>
          ))}
        </div>
      ) : (
        <Empty>{live ? 'Try changing the filters or refreshing the call list.' : undefined}</Empty>
      )}
    </>
  );
}
export { TeachingList } from './TeachingList';
export function Findings() {
  const { href } = useHubQuery();
  return (
    <>
      <PageHeading
        title="Internal findings"
        description="Evidence-led observations and follow-up raised during quality reviews."
        period={false}
      />
      <Panel
        title="Findings requiring attention"
        description="Sample findings · These are separate from respondent feedback"
        action={<Link to={href({ record: 'new-finding' })}>+ New finding</Link>}
      >
        <DataTable headers={['Finding', 'Source', 'Severity', 'Owner', 'Corrective work']}>
          {tickets.map((row) => (
            <tr key={row.id}>
              <td>{row.title}</td>
              <td>{row.source}</td>
              <td>
                <Badge tone={row.priority === 'High' ? 'red' : 'amber'}>{row.priority}</Badge>
              </td>
              <td>{row.owner}</td>
              <td>
                <Link to={href({ record: row.id, detail: 'summary' })}>View linked ticket →</Link>
              </td>
            </tr>
          ))}
        </DataTable>
      </Panel>
    </>
  );
}
export function TicketList({ team = false }: { team?: boolean }) {
  const { params, href } = useHubQuery();
  const rows = tickets.filter(
    (row) =>
      (!params.get('status') || row.status === params.get('status')) &&
      (!params.get('due') ||
        (params.get('due') === 'overdue' ? row.due && row.due < PREVIEW_TODAY : !row.due)),
  );
  return (
    <>
      <PageHeading
        title={team ? 'Team tickets' : 'Tickets'}
        description="Track corrective work. Closure requires a Quality Manager to verify the submitted solution."
        period={false}
      />
      <p className={styles.workSummary}>
        <strong>{params.get('examples') ? tickets.length : 0} open</strong> ·{' '}
        {params.get('examples') ? tickets.filter((row) => row.due && row.due < PREVIEW_TODAY).length : 0}{' '}
        overdue · UK date {dateLabel(PREVIEW_TODAY)}
      </p>
      <div className={styles.inlineFilters}>
        <Filter
          name="status"
          label="Status"
          all="All statuses"
          options={['Open', 'In progress', 'Awaiting verification', 'Resolved']}
        />
        <Filter
          name="due"
          label="Due date"
          all="Any due date"
          options={[
            ['overdue', 'Overdue'],
            ['none', 'No due date'],
          ]}
        />
        <ResetFilters />
        <Link className={styles.secondaryButton} to={href({ record: 'new-ticket' })}>
          + New ticket
        </Link>
      </div>
      {!params.get('examples') ? (
        <div className={styles.emptyWork}>
          <h3>No tickets have been raised yet</h3>
          <Link to={href({ examples: '1' })}>View sample tickets</Link>
        </div>
      ) : rows.length ? (
        <Panel title={`${rows.length} tickets`}>
          <DataTable headers={['Ticket', 'Owner', 'Priority', 'Due date', 'Status']}>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>
                  <RecordLink id={row.id}>{row.title}</RecordLink>
                  <small>{row.source}</small>
                </td>
                <td>{row.owner}</td>
                <td>
                  <Badge tone={row.priority === 'High' ? 'red' : 'neutral'}>{row.priority}</Badge>
                </td>
                <td>
                  {dateLabel(row.due)}
                  {row.due && row.due < PREVIEW_TODAY && <Badge tone="red">Overdue</Badge>}
                </td>
                <td>
                  <Badge>{row.status}</Badge>
                </td>
              </tr>
            ))}
          </DataTable>
        </Panel>
      ) : (
        <Empty title="No tickets match these filters" />
      )}
      {team && <PlanList embedded />}
    </>
  );
}
export function PlanList({ embedded = false }: { embedded?: boolean }) {
  const { href, params } = useHubQuery();
  return (
    <>
      {!embedded && (
        <PageHeading
          title="Action Plans"
          description="A plan closes after required steps have evidence, linked tickets are resolved and effectiveness is verified."
          period={false}
        />
      )}
      {!params.get('examples') ? (
        <>
          {embedded && <h3>Team action plans</h3>}
          <p className={styles.workSummary}>
            <strong>0 active</strong> of 0 plans · 0 overdue · UK date {dateLabel(PREVIEW_TODAY)}
          </p>
          <div className={styles.emptyWork}>
            <h3>No action plans have been created yet</h3>
            <Link to={href({ examples: '1' })}>View sample plans</Link> ·{' '}
            <Link to={href({ record: 'new-plan' })}>New action plan</Link>
          </div>
        </>
      ) : (
        <Panel
          title={embedded ? 'Team action plans' : 'Active improvement plans'}
          description={`${plans.length} active sample plans`}
          action={<Link to={href({ record: 'new-plan' })}>+ New action plan</Link>}
        >
          <div className={styles.grid2}>
            {plans.map((plan) => (
              <article className={styles.card} key={plan.id}>
                <RecordLink id={plan.id}>{plan.title}</RecordLink>
                <p>
                  {plan.owner} · Due {dateLabel(plan.due)}
                </p>
                <Progress value={plan.completed} total={plan.steps.length} label={plan.title} />
                <p>
                  {plan.completed} of {plan.steps.length} steps complete
                </p>
                <Badge>In progress</Badge>
              </article>
            ))}
          </div>
        </Panel>
      )}
    </>
  );
}
