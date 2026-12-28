import { useContext } from 'react';
import { LiveContext, distinct } from './liveData';
import { Link } from 'react-router-dom';
import { LockKeyhole } from 'lucide-react';
import {
  calls,
  coaches,
  dateLabel,
  feedbackTypes,
  filteredCalls,
  filteredFeedback,
  filteredSessions,
  inPeriod,
  percent,
  plans,
  PREVIEW_TODAY,
  reviewers,
  rubrics,
  sessions,
  tickets,
} from './previewData';
import {
  DataTable,
  DateFilters,
  Empty,
  Filter,
  Metric,
  PageHeading,
  Panel,
  Progress,
  RecordLink,
  ResetFilters,
  Refresh,
} from './ui';
import { HorizontalBars, MonthlyBars, SentimentDonut, SessionTrend, WeeklySentiment } from './Charts';
import { segments } from './chartPalette';
import { useHubQuery, HUB_TABS } from './location';
import styles from './QualityHub.module.css';
import { ManagerFilters } from './ManagerFilters';

const RAGS = ['Red', 'Amber', 'Green', 'No rating'];
const months = (rows: { date: string }[]) => [...new Set(rows.map((row) => row.date.slice(0, 7)))].sort();
export function SessionAnalytics({
  executive = false,
  human = false,
}: {
  executive?: boolean;
  human?: boolean;
}) {
  const { params, href } = useHubQuery();
  const live = useContext(LiveContext);
  const archive = live?.sessions.filter(
    (r) =>
      r.old &&
      inPeriod(r.date, params) &&
      (!params.get('coach') || params.get('coach') === r.coach) &&
      (!params.get('kind') || params.get('kind') === r.kind) &&
      (!params.get('rag') || params.get('rag') === r.old.rag),
  );
  const coachOptions = live ? distinct(live.sessions.filter((r) => r.old).map((r) => r.coach)) : coaches;
  const rows = archive
    ? archive.map((r) => ({
        ...r,
        review: 'Not started',
        state: 'Completed',
        score: r.old!.score,
        rag: r.old!.rag || 'none',
        sampleCriteria: [] as string[],
      }))
    : filteredSessions(params);
  const completed = rows.filter((row) => (human ? row.review === 'Signed' : row.state === 'Completed'));
  const distribution = (subset: Array<(typeof rows)[number]>) =>
    ['red', 'amber', 'green', 'none'].map((rag) => subset.filter((row) => row.rag === rag).length);
  const average = (subset: Array<(typeof rows)[number]>) => {
    const scores = subset.flatMap((s) => (s.score === null ? [] : [s.score]));
    return scores.length ? (scores.reduce((sum, n) => sum + n, 0) / scores.length).toFixed(2) : '—';
  };
  const trend = months(completed).map((period) => ({
    period,
    values: distribution(completed.filter((row) => row.date.startsWith(period))),
  }));
  const kinds = (['PR', 'MCM'] as const).filter((kind) => !params.get('kind') || kind === params.get('kind'));
  const legacy = new Map<
    string,
    {
      kind: 'PR' | 'MCM';
      criterion: { id: string; label: string };
      red: number;
      amber: number;
      total: number;
    }
  >();
  for (const row of archive ?? []) {
    const seen = new Set<string>();
    for (const [label, rag] of row.old!.metrics) {
      if (!label || seen.has(label)) continue;
      seen.add(label);
      const id = JSON.stringify([row.kind, row.old!.version, label]);
      const value = legacy.get(id) ?? {
        kind: row.kind,
        criterion: { id, label: label + ' · ' + row.old!.version },
        red: 0,
        amber: 0,
        total: 0,
      };
      value.total++;
      if (rag === 'red' || rag === 'amber') value[rag]++;
      legacy.set(id, value);
    }
  }
  const concerns = live
    ? [...legacy.values()].filter((v) => v.red + v.amber).sort((a, b) => b.red - a.red || b.amber - a.amber)
    : kinds
        .flatMap((kind) => {
          const selected = completed.filter((row) => row.kind === kind);
          return rubrics[kind].criteria
            .filter((item) => !item.deterministic)
            .map((criterion, i) => {
              const ratings = selected.map((row) => row.sampleCriteria[i]);
              return {
                kind,
                criterion,
                red: ratings.filter((r) => r === 'red').length,
                amber: ratings.filter((r) => r === 'amber').length,
                total: selected.length,
              };
            });
        })
        .filter((item) => item.total)
        .sort((a, b) => b.red - a.red || b.amber - a.amber);
  return (
    <>
      {executive ? (
        <>
          <PageHeading
            title="Session quality"
            description="Progress reviews and monthly coaching · UK session dates"
          />
          <div className={styles.inlineFilters}>
            <nav className={styles.segmented} aria-label="Report category">
              {HUB_TABS['executive/sessions'].map((tab) => (
                <Link
                  key={tab.id}
                  to={href({ tab: tab.id })}
                  aria-current={tab.id === (human ? 'human' : 'ai') ? 'page' : undefined}
                >
                  {tab.label}
                </Link>
              ))}
            </nav>
            <Filter name="kind" label="Session type" all="All session types" options={['PR', 'MCM']} />
            <Filter name="coach" label="Coach" all="All coaches" options={coachOptions} />
            {live && (
              <Filter
                name="criteria"
                label="Assessment criteria"
                defaultValue="new"
                options={[
                  ['new', 'New Criteria'],
                  ['old', 'Old Criteria'],
                  ['all', 'All'],
                ]}
              />
            )}
            {Array.from(params.keys()).some((k) => !['mode', 'page', 'tab', 'period'].includes(k)) && (
              <ResetFilters />
            )}
          </div>
          <p className={styles.scopeNote}>
            {live
              ? 'Old Criteria · Original AI ratings · UK session dates'
              : human
                ? 'Historical human IQA reviews · Signed reports only'
                : 'New era AI reports · Source overall RAG and numeric 1–5 scores are separate. All learner statuses in this sample.'}
          </p>
          <div className={styles.metrics3}>
            <Metric
              title={human ? 'Signed human reviews' : 'Completed AI reports'}
              value={completed.length}
              note={human ? 'Reviews signed by a reviewer' : 'Completed reports with source content'}
            />
            <Metric
              title={human ? 'Human average rating' : 'AI average rating'}
              value={average(completed) + ' / 5'}
              note={completed.filter((r) => r.score != null).length + ' numerically scored reports'}
              tone="purple"
            />
            <Metric
              title={human ? 'Human red reviews' : 'AI red reports'}
              value={completed.filter((row) => row.rag === 'red').length}
              note={'Of ' + completed.length + ' completed reports'}
              tone="red"
            />
          </div>
          <div className={styles.grid2}>
            <Panel
              title="Rating distribution"
              className={styles.distribution}
              description={human ? 'Human categorical outcomes' : 'AI categorical outcomes'}
            >
              <HorizontalBars
                percentScale
                segments={segments(RAGS)}
                rows={kinds.map((kind) => ({
                  label: (human ? 'Human' : 'AI') + ' · ' + kind,
                  values: distribution(completed.filter((row) => row.kind === kind)),
                }))}
              />
            </Panel>
            <Panel title="Monthly quality trend">
              <MonthlyBars segments={segments(RAGS)} rows={trend} />
            </Panel>
          </div>
          <Panel
            title={human ? 'Criteria requiring follow-up' : 'Recurring AI concerns'}
            description="Criteria counts can overlap across reports."
            action={
              <Link to={href({ mode: 'manager', page: 'analytics', tab: human ? 'human' : 'ai' })}>
                View all
              </Link>
            }
          >
            {concerns.slice(0, 3).map(({ kind, criterion, red, amber, total }) => (
              <div className={styles.concern} key={kind + criterion.id}>
                <span>
                  {criterion.label} <small>{kind}</small>
                </span>
                <span>
                  <b>{red} red</b> · {amber} amber / {total} reports
                </span>
              </div>
            ))}
            {!concerns.length && <Empty />}
          </Panel>
        </>
      ) : (
        <>
          <div className={styles.filterGrid}>
            <Filter name="kind" label="Session type" all="PR and MCM" options={['PR', 'MCM']} />
            <Filter
              name="rag"
              label="Rating"
              all="All ratings"
              options={[
                ['red', 'Red'],
                ['amber', 'Amber'],
                ['green', 'Green'],
              ]}
            />
            <DateFilters prefix="Session" />
          </div>
          <div className={styles.sourceLine}>
            Session quality · {live ? 'Old Criteria' : 'Sample reports'} · UK time <Refresh />{' '}
            <ResetFilters />
          </div>
          <Panel
            icon={human ? 'users' : 'bot'}
            title={human ? 'Human IQA rating by session type' : 'AI overall rating by session type'}
            description={
              human
                ? 'Signed human reviews only.'
                : 'Analysed reports only. AI-generated, not human-approved.'
            }
          >
            <DataTable
              headers={[
                'Session type',
                human ? 'Signed' : 'Analysed',
                'Red',
                'Amber',
                'Green',
                human ? 'Rating / 5' : 'AI rating / 5',
                ...(live ? [] : ['Awaiting analysis', 'Failed']),
              ]}
            >
              {kinds.map((kind) => {
                const selected = completed.filter((row) => row.kind === kind);
                return (
                  <tr key={kind}>
                    <td>{kind === 'PR' ? 'Progress reviews' : 'Monthly coaching (MCM)'}</td>
                    <td>{selected.length}</td>
                    {distribution(selected)
                      .slice(0, 3)
                      .map((n, i) => (
                        <td key={i}>
                          <span className={i === 0 ? styles.negative : ''}>{n}</span> ·{' '}
                          {percent(n, selected.length)}
                        </td>
                      ))}
                    <td>
                      <strong>{average(selected)}</strong>
                    </td>
                    {!live &&
                      ['Queued', 'Failed'].map((state) => (
                        <td key={state}>
                          {rows.filter((row) => row.kind === kind && row.state === state).length}
                        </td>
                      ))}
                  </tr>
                );
              })}
            </DataTable>
          </Panel>
          <Panel
            icon={human ? 'users' : 'bot'}
            className={styles.criteriaPanel}
            title={human ? 'Human IQA criteria of concern' : 'AI criteria of concern'}
            description="Number of reports in which each criterion was rated red or amber · Sorted by red"
          >
            {concerns.length ? (
              <DataTable headers={['Criterion', 'Type', 'Red', 'Amber', 'Of reports']}>
                {concerns.map(({ kind, criterion, red, amber, total }) => (
                  <tr key={kind + criterion.id}>
                    <td>{criterion.label}</td>
                    <td title={live ? 'Old Criteria' : rubrics[kind].version}>{kind}</td>
                    <td>
                      <b className={styles.negative}>{red}</b> · {percent(red, total)}
                    </td>
                    <td>
                      {amber} · {percent(amber, total)}
                    </td>
                    <td>{total}</td>
                  </tr>
                ))}
              </DataTable>
            ) : (
              <Empty />
            )}
          </Panel>
          <div className={styles.privacyNote}>
            <span className={styles.panelIcon}>
              <LockKeyhole size={16} />
            </span>
            <div>
              <strong>
                {live
                  ? 'Old Criteria · Original source ratings'
                  : 'Individual sessions are not shown in this preview'}
              </strong>
              <p>
                AI reports and human reviews cover different sets of sessions.{' '}
                <Link to={href({ page: 'reports', sub: 'reports' })}>
                  {live ? 'Open reports' : 'Open sample reports'}
                </Link>
              </p>
            </div>
          </div>
        </>
      )}
      {executive && (
        <details className={styles.card}>
          <summary>Coach quality trends</summary>
          <DataTable headers={['Coach', 'Completed', 'Red', 'Average rating']}>
            {coachOptions.map((coach) => {
              const selected = completed.filter((row) => row.coach === coach);
              return (
                <tr key={coach}>
                  <td>
                    <Link to={href({ mode: 'manager', page: 'reports', sub: 'reports', coach })}>
                      {coach}
                    </Link>
                  </td>
                  <td>{selected.length}</td>
                  <td>{selected.filter((row) => row.rag === 'red').length}</td>
                  <td>{average(selected)}</td>
                </tr>
              );
            })}
          </DataTable>
        </details>
      )}
    </>
  );
}
export function Coverage() {
  const { href } = useHubQuery();
  const eligible = sessions.filter(
    (row) => row.state === 'Completed' && row.date >= (row.kind === 'PR' ? '2026-09-16' : '2026-11-16'),
  );
  return (
    <>
      <PageHeading
        title="IQA coverage"
        description="Current Active learners · Human sign-off within rolling review windows"
        period={false}
      />
      <p className={styles.scopeNote}>
        Sample operational windows as of {dateLabel(PREVIEW_TODAY)}. Analytics date filters do not change
        these windows.
      </p>
      <div className={styles.grid2}>
        {(['PR', 'MCM'] as const).map((kind) => {
          const rows = eligible.filter((row) => row.kind === kind);
          const signed = rows.filter((row) => row.review === 'Signed').length;
          return (
            <Panel
              key={kind}
              title={kind === 'PR' ? 'Progress Review' : 'Monthly Coaching'}
              description={
                kind === 'PR'
                  ? 'Last three rolling calendar months · 16 Sep – 16 Dec 2026 (UK)'
                  : 'Last one rolling calendar month · 16 Nov – 16 Dec 2026 (UK)'
              }
            >
              <div className={styles.coverageValue}>
                <strong>{percent(signed, rows.length)}</strong>
                <span>
                  {signed} signed / {rows.length} eligible
                </span>
              </div>
              <Progress value={signed} total={rows.length} label={`${kind} IQA coverage`} />
              <p>{rows.length - signed} remaining in this window</p>
            </Panel>
          );
        })}
      </div>
      <div className={styles.statStrip}>
        {[
          [
            'Historical backlog',
            sessions.filter(
              (row) => row.state === 'Completed' && !eligible.includes(row) && row.review !== 'Signed',
            ).length,
          ],
          ['Allocated coaches', coaches.length],
          ['In progress', eligible.filter((row) => row.review === 'In progress').length],
          ['Eligible sessions', eligible.length],
        ].map(([label, value]) => (
          <div key={label}>
            <span>{label}</span>
            <strong>{value}</strong>
          </div>
        ))}
      </div>
      <div className={styles.grid2}>
        <Panel
          title="Monthly review completion"
          description="Eligible work in each session type’s current window"
        >
          {[...new Set(eligible.map((row) => row.date.slice(0, 7)))].sort().map((month) => {
            const rows = eligible.filter((row) => row.date.startsWith(month));
            const signed = rows.filter((row) => row.review === 'Signed').length;
            return (
              <div className={styles.progressRow} key={month}>
                <div>
                  <span>{month}</span>
                  <span>
                    {signed} / {rows.length} signed · {percent(signed, rows.length)}
                  </span>
                </div>
                <Progress value={signed} total={rows.length} label={month} />
              </div>
            );
          })}
        </Panel>
        <Panel title="Coverage by reviewer" description="Current-window sample work">
          {reviewers.map((reviewer) => {
            const rows = eligible.filter((row) => row.reviewer === reviewer);
            const signed = rows.filter((row) => row.review === 'Signed').length;
            return (
              <div className={styles.progressRow} key={reviewer}>
                <div>
                  <Link to={href({ mode: 'manager', page: 'reports', sub: 'reports', reviewer })}>
                    {reviewer}
                  </Link>
                  <span>
                    {signed} / {rows.length}
                  </span>
                </div>
                <Progress value={signed} total={rows.length} label={reviewer} />
              </div>
            );
          })}
        </Panel>
      </div>
      <details className={styles.card}>
        <summary>Eligibility and backlog definitions</summary>
        <p>
          Coverage requires a completed, assessable report and a human signature against the same source
          version. Historical outstanding work is shown separately. These are sample records for reviewing the
          interface.
        </p>
      </details>
    </>
  );
}

export function CallAnalytics({ manager = false }: { manager?: boolean } = {}) {
  const { params } = useHubQuery();
  const live = useContext(LiveContext);
  const employees = live ? distinct(live.calls.map((c) => c.employee)) : coaches;
  const rows = filteredCalls(params, live?.calls);
  const answered = rows.filter((row) => row.answered);
  const recordings = live
    ? live.calls
        .filter((c) => rows.includes(c))
        .flatMap((c) => c.recordings.map((r) => ({ ...r, employee: c.employee })))
    : answered.map((c) => ({ rating: c.rating, employee: c.employee, score: null }));
  const rated = recordings.filter((row) => row.rating && row.rating !== 'Not rated');
  const labels = ['Excellent', 'Good', 'Bad', 'Not rated'];
  return (
    <>
      {manager ? (
        <div className={styles.filterGrid}>
          <Filter name="employee" label="Employee" all="All employees" options={employees} />
          <DateFilters prefix="Call" />
          <ResetFilters />
        </div>
      ) : (
        <PageHeading
          title="Call quality"
          description="Engagement conversations · Grouped by matched employee"
        />
      )}
      <p className={styles.scopeNote}>
        AI categories assess recordings, not call counts.{' '}
        {live ? 'Latest analysis per recording.' : 'This view contains sample aggregates only.'}
      </p>
      <div className={styles.metrics4}>
        <Metric title="Matched calls" value={rows.length} note={`${answered.length} answered`} />
        <Metric
          title="AI-rated recordings"
          value={rated.length}
          note={labels
            .slice(0, 3)
            .map((label) => `${rated.filter((row) => row.rating === label).length} ${label.toLowerCase()}`)
            .join(' · ')}
          tone="blue"
        />
        <Metric
          title="Not rated"
          value={recordings.filter((row) => row.rating === 'Not rated').length}
          note="An explicit not-rated outcome"
          tone="purple"
        />
        <Metric
          title="Human-approved coverage"
          value={percent(answered.filter((row) => row.review === 'Signed').length, answered.length)}
          note={`${answered.filter((row) => row.review === 'Signed').length} signed / ${answered.length} answered calls`}
          tone="purple"
        />
      </div>
      <div className={styles.grid2 + ' ' + styles.callCharts}>
        <Panel
          title="Call quality by employee"
          description={
            live ? 'Categorical AI ratings · Matched employees' : 'Categorical AI ratings · Sample employees'
          }
        >
          <HorizontalBars
            segments={segments(labels)}
            rows={employees.map((employee) => ({
              label: employee,
              values: labels.map(
                (label) =>
                  recordings.filter((row) => row.employee === employee && row.rating === label).length,
              ),
            }))}
          />
          {!live && (
            <details className={styles.history}>
              <summary>Former employees · Historical calls</summary>No historical employee records in this
              sample.
            </details>
          )}
        </Panel>
        <Panel title="Calls per month" description="Matched calls · UK call date">
          <MonthlyBars
            segments={segments(['Answered', 'Not answered'])}
            rows={months(rows.filter((row) => row.date)).map((month) => ({
              period: month,
              values: [true, false].map(
                (state) => rows.filter((row) => row.date?.startsWith(month) && row.answered === state).length,
              ),
            }))}
          />
        </Panel>
      </div>
      <Panel
        title="Counts by employee"
        description="AI numeric scores and signed human reviews remain separate"
      >
        <DataTable
          headers={[
            'Employee',
            'Calls',
            'Answered',
            'AI-rated',
            'Bad',
            'AI score / 5',
            'Human signed · all time',
          ]}
        >
          {employees.map((employee) => {
            const scores = recordings.filter((r) => r.employee === employee && r.score != null);
            const selected = rows.filter((row) => row.employee === employee);
            return (
              <tr key={employee}>
                <td>{employee}</td>
                <td>{selected.length}</td>
                <td>{selected.filter((row) => row.answered).length}</td>
                <td>{rated.filter((r) => r.employee === employee).length}</td>
                <td>{rated.filter((r) => r.employee === employee && r.rating === 'Bad').length}</td>
                <td>
                  {scores.length
                    ? (scores.reduce((n, r) => n + Number(r.score), 0) / scores.length).toFixed(2) +
                      ' (n ' +
                      scores.length +
                      ')'
                    : 'Not scored'}
                </td>
                <td>{selected.filter((row) => row.review === 'Signed').length}</td>
              </tr>
            );
          })}
        </DataTable>
      </Panel>
      <details className={styles.card}>
        <summary>Separate scores and analysis coverage</summary>Recording ratings and signed human reviews use
        separate counts. Unanswered calls are excluded from coverage.
      </details>
    </>
  );
}

export function FeedbackAnalytics({ detailed = false }: { detailed?: boolean }) {
  const { params, update } = useHubQuery();
  const live = useContext(LiveContext);
  const rows = filteredFeedback(params, live?.responses);
  const types = live ? distinct(live.responses.map((r) => r.type)) : feedbackTypes;
  const labels = [
    'Positive',
    'Neutral',
    'Negative',
    ...(rows.some((r) => r.sentiment === 'Unscored') ? ['Unscored'] : []),
  ];
  const managerColours: Record<string, string> = { Positive: '#087f62', Neutral: '#edaa36', Negative: '#b72d4d', Unscored: '#64748b' };
  const palette = segments(labels).map(segment => ({
    ...segment,
    colour: detailed ? (managerColours[segment.label] ?? segment.colour) : segment.colour,
  }));
  const counts = (subset: Array<(typeof rows)[number]>) =>
    palette.map((segment) => ({
      ...segment,
      count: subset.filter((row) => row.sentiment === segment.label).length,
    }));
  const byType = types
    .filter((type) => !params.get('form') || params.get('form') === type)
    .map((type) => {
      const selected = rows.filter((row) => row.type === type);
      return { type, total: selected.length, mix: counts(selected) };
    });
  const all = new URLSearchParams(params);
  all.delete('sentiment');
  const unfiltered = filteredFeedback(all, live?.responses);
  const typeFilter = (
    <Filter
      name="form"
      label="Feedback type"
      all={detailed ? 'All types' : 'All form types'}
      options={types}
    />
  );
  const includeT = (
    <label className={styles.check}>
      <input
        type="checkbox"
        checked={params.get('includeT') === '1'}
        onChange={(e) => update({ includeT: e.target.checked ? '1' : null })}
      />
      Include (T) forms
    </label>
  );
  if (detailed)
    return (
      <>
        <PageHeading
          title="Feedback responses"
          description="Completed feedback forms from the LMS, each response counted once."
          period={false}
        />
        <div className={styles.sourceLine}>
          <span className={styles.sourceChip}>LMS Feedback</span>{' '}
          {live ? 'Completed responses' : 'Sample responses'} · UK time <Refresh />
        </div>
        <ManagerFilters leading={typeFilter} extraKeys={['sentiment', 'includeT']}>
          <div className={styles.filterGrid}>
            <Filter name="sentiment" label="Classification" all="All classifications" options={labels} />
            <DateFilters prefix="Submitted" />
            {includeT}
          </div>
        </ManagerFilters>
        <div className={styles.metrics3}>
          <Metric title="Completed responses" value={rows.length} note="Each response counted once · Current filters" />
          <Metric title="Negative responses" value={rows.filter(row => row.sentiment === 'Negative').length}
            note={percent(rows.filter(row => row.sentiment === 'Negative').length, rows.length) + ' of completed responses'} tone="red" />
          <Metric title="Positive responses" value={rows.filter(row => row.sentiment === 'Positive').length}
            note={percent(rows.filter(row => row.sentiment === 'Positive').length, rows.length) + ' of completed responses'} tone="green" />
        </div>
        <div className={styles.pills}>
          <button aria-pressed={!params.get('sentiment')} onClick={() => update({ sentiment: null })}>
            All completed {unfiltered.length}
          </button>
          {counts(unfiltered)
            .reverse()
            .map((v) => (
              <button
                key={v.key}
                aria-pressed={params.get('sentiment') === v.key}
                onClick={() => update({ sentiment: v.key })}
              >
                <i className={styles.swatch} style={{ background: v.colour }} />
                {v.label} {v.count}
              </button>
            ))}
          {params.size > 3 && <ResetFilters />}
        </div>
        <Panel title="Feedback by type" description="Choose a feedback type to focus the page. Counts follow the selected filters.">
          <div className={styles.managerFeedbackGrid}>
            {byType.filter(item => item.total > 0).map(({ type, total, mix }) => <div key={type} className={styles.managerFeedbackRow}>
              <div><button className={styles.textButton} onClick={() => update({ form: type })}>{type}</button><span>{total} responses</span></div>
              <div className={styles.managerFeedbackTrack} role="img" aria-label={`${type}: ${mix.map(item => item.label + ' ' + item.count).join(', ')}`}>
                {[...mix].reverse().filter(item => item.count > 0).map(item => <span key={item.key} data-sentiment={item.label}
                  style={{ width: `${item.count / total * 100}%`, background: item.colour }} title={`${item.label}: ${item.count}`}>
                  {item.count / total >= 0.15 && <b>{percent(item.count, total)}</b>}
                </span>)}
              </div>
            </div>)}
          </div>
          {!rows.length && <Empty title="No feedback matches these filters" />}
          <div className={styles.legend}>
            {[...palette].reverse().map(item => <span key={item.key} className={styles.legendItem}>
              <i className={styles.swatch} style={{ background: item.colour }} />{item.label}
            </span>)}
          </div>
          <details className={styles.managerDetailDisclosure}><summary>Show exact counts</summary>
          <DataTable headers={['Feedback type', 'Completed', ...[...labels].reverse(), 'Mix']}>
            {[...byType, { type: 'All types', total: rows.length, mix: counts(rows) }].map(
              ({ type, total, mix }) => (
                <tr key={type}>
                  <td>{type}</td>
                  <td>
                    <b>{total}</b>
                  </td>
                  {[...mix].reverse().map((v) => (
                    <td key={v.label}>
                      <span className={v.label === 'Negative' && v.count ? styles.negative : ''}>
                        {v.count}
                      </span>
                    </td>
                  ))}
                  <td>
                    <div className={styles.mix}>
                      {[...mix].reverse().map((v) => (
                        <span key={v.label} style={{ background: v.colour, flex: v.count }} />
                      ))}
                    </div>
                  </td>
                </tr>
              ),
            )}
          </DataTable>
          </details>
        </Panel>
        <details className={styles.managerDetailDisclosure} open={!!params.get('record')}><summary>Show response details ({rows.length})</summary>
        <Panel
          icon="message"
          title="Completed response details"
          description="One logical response per delivery. Unscored responses have no valid included score."
        >
          {rows.length ? (
            <div className={styles.responseList}>
              {rows.map((row) => (
                <article key={row.id}>
                  <RecordLink id={row.id}>{row.type}</RecordLink>
                  <p>
                    {row.name} · {dateLabel(row.date)}
                  </p>
                  <p>
                    {row.sentiment} {row.score != null && '· ' + row.score + '/100'}
                  </p>
                </article>
              ))}
            </div>
          ) : (
            <Empty />
          )}
        </Panel>
        </details>
      </>
    );
  return (
    <>
      <PageHeading title="Respondent feedback" description="Completed LMS responses · UK submission dates" />
      <div className={styles.inlineFilters}>
        {typeFilter}
        {includeT}
        <span className={styles.muted}>Completed, deduplicated LMS responses · Submission date</span>
        {params.get('form') && <ResetFilters />}
      </div>
      <div className={styles.grid2}>
        <Panel
          title="Response sentiment"
          description="Percentages use all completed responses, including unscored"
        >
          <SentimentDonut values={counts(rows)} />
        </Panel>
        <Panel title="Feedback sentiment trend" description="Completed responses per week · Same colour key">
          <WeeklySentiment rows={rows} />
        </Panel>
      </div>
      <Panel
        title="Feedback by form type"
        description="Sorted by negative rate, then count, so small response groups remain visible."
      >
        <DataTable headers={['Form type', 'Completed', 'Negative', 'Negative rate', 'Unscored']}>
          {byType
            .filter((item) => item.total)
            .sort((a, b) => b.mix[2].count / b.total - a.mix[2].count / a.total || b.total - a.total)
            .map(({ type, total, mix }) => (
              <tr key={type}>
                <td>
                  <button className={styles.textButton} onClick={() => update({ form: type })}>
                    {type}
                  </button>
                </td>
                <td>{total}</td>
                <td>
                  <span className={mix[2].count ? styles.negative : ''}>{mix[2].count}</span>
                </td>
                <td>{percent(mix[2].count, total)}</td>
                <td>{mix[3]?.count ?? 0}</td>
              </tr>
            ))}
        </DataTable>
      </Panel>
    </>
  );
}

export function ActionsOverview() {
  const { href, params } = useHubQuery();
  const sample = params.get('examples') === '1';
  const work = sample ? tickets : [];
  const active = sample ? plans : [];
  const overdue = work.filter((row) => row.due && row.due < PREVIEW_TODAY).length;
  return (
    <>
      <PageHeading
        title="Corrective actions"
        description="Tickets, action plans and findings saved in this quality system"
        period={false}
      />
      <p className={styles.scopeNote}>
        Application-owned corrective work · All time · Read-only.{' '}
        <Link to={href({ examples: sample ? null : '1' })}>
          {sample ? 'Show empty state' : 'View sample tickets and plans'}
        </Link>
      </p>
      <div className={styles.metrics4}>
        <Metric title="Open tickets" value={work.length} note="All unresolved workflow stages" />
        <Metric title="Overdue tickets" value={overdue} note="Explicit due date has passed" tone="blue" />
        <Metric
          title="Awaiting verification"
          value={work.filter((row) => row.status === 'Awaiting verification').length}
          note="Submitted for manager approval"
          tone="purple"
        />
        <Metric
          title="High-severity findings"
          value={work.filter((row) => row.priority === 'High').length}
          note={'Among ' + work.length + ' unresolved findings'}
        />
      </div>
      <div className={styles.grid2}>
        <Panel title="Ticket status distribution">
          {sample ? (
            <DataTable headers={['Status', 'Tickets']}>
              {['Open', 'In progress', 'Awaiting verification'].map((status) => (
                <tr key={status}>
                  <td>{status}</td>
                  <td>{work.filter((row) => row.status === status).length}</td>
                </tr>
              ))}
            </DataTable>
          ) : (
            <div className={styles.noTickets}>
              <h2>No tickets recorded</h2>
              <p>There are no open, assigned, in-progress, verification or resolved tickets in this view.</p>
              <p className={styles.muted}>This does not establish that all quality issues are resolved.</p>
            </div>
          )}
        </Panel>
        <Panel title="Action plan completion" description="Plan-level status, not individual step completion">
          <div className={styles.coverageValue}>
            <strong>{active.length ? '0%' : 'No plans'}</strong>
            <span>0 closed · {active.length} active</span>
          </div>
          <Progress value={0} total={active.length} label="Closed plans" />
          <div className={styles.history}>
            <h3>Outstanding corrective work</h3>
            <div className={styles.statStrip}>
              <div>
                <span>Open / in-progress findings</span>
                {work.length} / {work.filter((row) => row.status === 'In progress').length}
              </div>
              <div>
                <span>Overdue plans</span>
                {active.filter((row) => row.due < PREVIEW_TODAY).length}
              </div>
              <div>
                <span>Tickets without a deadline</span>
                {work.filter((row) => !row.due).length}
              </div>
            </div>
          </div>
          <p className={styles.muted}>
            No recorded work is not evidence that every quality issue has been addressed.
          </p>
        </Panel>
      </div>
      <details className={styles.card}>
        <summary>Historical source IQA actions</summary>No historical actions are connected in this preview.
      </details>
    </>
  );
}
export function ExecutiveOverview() {
  const { params, href } = useHubQuery();
  const rows = filteredSessions(params).filter((row) => row.state === 'Completed');
  const shownTickets = params.get('examples') === '1' ? tickets : [];
  const shownPlans = params.get('examples') === '1' ? plans : [];
  const feedback = filteredFeedback(params);
  const selectedCalls = calls.filter((row) => inPeriod(row.date, params));
  const eligible = sessions.filter(
    (row) => row.state === 'Completed' && row.date >= (row.kind === 'PR' ? '2026-09-16' : '2026-11-16'),
  );
  return (
    <>
      <PageHeading title="Quality overview" description="Quality performance and management priorities" />
      <p className={styles.scopeNote}>
        Quality results · IQA uses rolling review windows · All figures below are sample data
      </p>
      <div className={styles.metrics4}>
        <Metric
          title="Session Quality"
          value={percent(rows.filter((row) => row.rag === 'green').length, rows.length)}
          note={
            rows.filter((row) => row.rag === 'green').length +
            ' of ' +
            rows.length +
            ' analysed sessions · ' +
            rows.filter((row) => row.rag === 'red').length +
            ' red'
          }
          tag="AI Green share · Not a human approval"
          to={href({ page: 'sessions' })}
        />
        <Metric
          title="IQA Coverage"
          value={percent(eligible.filter((row) => row.review === 'Signed').length, eligible.length)}
          note={`${eligible.filter((row) => row.review === 'Signed').length} signed / ${eligible.length} eligible`}
          tone="purple"
          tag="Human sign-off · Current reviews"
          to={href({ page: 'coverage' })}
        />
        <Metric
          title="Call Quality"
          value={selectedCalls.filter((row) => row.rating === 'Bad').length}
          note={`Bad / ${selectedCalls.filter((row) => row.rating !== 'Not rated').length} AI-rated recordings`}
          tone="red"
          tag="AI · Answered-call recordings"
          to={href({ page: 'calls' })}
        />
        <Metric
          title="Respondent Feedback"
          value={percent(feedback.filter((row) => row.sentiment === 'Positive').length, feedback.length)}
          note={`${feedback.filter((row) => row.sentiment === 'Positive').length} of ${feedback.length} positive`}
          tone="green"
          tag="LMS scoring · Positive share"
          to={href({ page: 'feedback' })}
        />
      </div>
      <div className={styles.overviewGrid}>
        <Panel title="Management attention" description="Attention indicators, not approved risk ratings.">
          {[
            {
              value: rows.filter((row) => row.rag === 'red').length,
              label: 'AI session reports needing review',
              page: 'sessions',
            },
            {
              value: feedback.filter((row) => row.sentiment === 'Negative').length,
              label: 'Negative feedback responses',
              page: 'feedback',
            },
            {
              value: shownTickets.filter((row) => row.due && row.due < PREVIEW_TODAY).length,
              label: 'Corrective actions past their due date',
              page: 'actions',
            },
          ].map((item) => (
            <div className={styles.attention} key={item.page}>
              <strong>{item.value}</strong>
              <div>
                {item.label}
                <small>Quality Manager</small>
              </div>
              <Link to={href({ page: item.page })}>Review →</Link>
            </div>
          ))}
        </Panel>
        <SessionTrend
          rows={months(rows).map((period) => {
            const selected = rows.filter((row) => row.date.startsWith(period));
            return {
              period,
              positive: selected.filter((row) => row.rag === 'green').length,
              total: selected.length,
            };
          })}
        />
        <Panel
          title="Corrective actions"
          description="Tickets, findings and plans"
          action={<Link to={href({ page: 'actions' })}>Details →</Link>}
        >
          <div className={styles.miniStats}>
            {[
              ['Open tickets', shownTickets.length],
              ['Overdue', shownTickets.filter((row) => row.due && row.due < PREVIEW_TODAY).length],
              [
                'Awaiting verification',
                shownTickets.filter((row) => row.status === 'Awaiting verification').length,
              ],
              ['Active plans', shownPlans.length],
            ].map(([label, value]) => (
              <div key={label}>
                <span>{label}</span>
                <strong>{value}</strong>
              </div>
            ))}
          </div>
          <p className={styles.muted}>No tickets recorded does not mean no quality issues.</p>
        </Panel>
      </div>
      <details className={styles.sourceDetails}>
        <summary>Data freshness and scope</summary>
        <p>
          This is the interface preview. Synthetic records demonstrate the layouts and controls. Live sources,
          processing and saving will be connected in the next phase.
        </p>
      </details>
    </>
  );
}
