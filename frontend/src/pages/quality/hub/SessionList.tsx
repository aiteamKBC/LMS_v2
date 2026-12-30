import { useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import { Check, ClipboardCheck, Maximize2, Minus, PhoneCall, X } from 'lucide-react';
import { useHubQuery } from './location';
import { ReportDetailsLink } from './ReportDetailsLink';
import { dateLabel, rubrics } from './previewData';
import type { Session } from './liveData';
import { Badge } from './ui';
import css from './SessionList.module.css';
import { CriterionColumnHeader } from './CriterionColumnHeader';
const limit = 20;
const counted = (count: number, unit: string) => count + ' ' + unit + (count === 1 ? '' : 's');
const markers = {
  green: [Check, 'Met'],
  amber: [Minus, 'Partially met'],
  red: [X, 'Not met'],
} as const;
const details = (s: Session) => (s.detail?.sessionId === s.id ? s.detail : undefined);
function callSummary(s: Session) {
  const calls = details(s)?.calls;
  return calls
    ? { count: calls.length, recorded: calls.filter((c) => c.recordings.length).length }
    : s.callSummary;
}
const withAudio = (s: Session) => !!callSummary(s)?.recorded;
const hasCalls = (s: Session) => !!callSummary(s)?.count;

function columns(rows: Session[], old: boolean, kind: Session['kind']) {
  return old
    ? Array.from(new Set(rows.flatMap((s) => s.old?.metrics.map(([label]) => label) ?? []))).map((label) => ({
        id: label,
        label,
      }))
    : rubrics[kind].criteria;
}
export function SessionList({ sessions }: { sessions: Session[] }) {
  const { params, update, href, inspectionNav } = useHubQuery();
  const team = params.get('mode') === 'team';
  const old = !team && params.get('criteria') === 'old';
  const all = !team && params.get('criteria') === 'all';
  const workspace = team || params.get('mode') === 'manager';
  const full = params.get('list') === 'expanded';
  const coach = params.get('coach');
  const requestedKind = params.get('kind');
  const dialog = useRef<HTMLDialogElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = dialog.current;
    if (full) el?.showModal();
    return () => el?.close();
  }, [full]);
  const hasReport = (s: Session) => (old ? !!s.old : s.answers.length > 0);
  const matching = sessions.filter((s) => {
    const calls = callSummary(s);
    switch (params.get('links')) {
      case 'linked':
        if (!hasCalls(s)) return false;
        break;
      case 'recorded':
        if (!withAudio(s)) return false;
        break;
      case 'none':
        if (calls?.count !== 0) return false;
        break;
    }
    switch (params.get('available')) {
      case 'reports':
        if (!hasReport(s)) return false;
        break;
      case 'pending':
        if (hasReport(s)) return false;
        break;
      case 'transcript':
        if (!s.transcript) return false;
        break;
      case 'missing':
        if (s.transcript) return false;
        break;
    }
    const rating = params.get('outcome');
    return (
      !rating ||
      (old ? s.old?.metrics.some(([, r]) => r === rating) : s.answers.some((a) => a.rag === rating))
    );
  });
  const kind =
    requestedKind === 'MCM' || requestedKind === 'PR'
      ? requestedKind
      : matching.some((s) => s.kind === 'PR') || !matching.length
        ? 'PR'
        : 'MCM';
  const filtered = matching.filter((s) => s.kind === kind);
  const order = params.get('order');
  filtered.sort((a, b) =>
    order === 'learner'
      ? (a.learner || '').localeCompare(b.learner || '')
      : order === 'first'
        ? Number(hasReport(b)) - Number(hasReport(a)) || b.date.localeCompare(a.date)
        : order === 'oldest'
          ? a.date.localeCompare(b.date)
          : b.date.localeCompare(a.date),
  );
  const requested = Number(params.get('offset'));
  const offset =
    Number.isInteger(requested) && requested > 0 && requested < filtered.length
      ? Math.floor(requested / limit) * limit
      : 0;
  useEffect(() => {
    if (scroller.current) {
      scroller.current.scrollTop = 0;
      scroller.current.scrollLeft = 0;
    }
  }, [offset, kind, order, old, coach]);
  const cols = columns(filtered, old, kind);
  const count = filtered.length;
  const coverage = filtered.some(callSummary);
  const option = (key: string, label: string, options: [string, string][]) => (
    <select
      aria-label={label}
      value={params.get(key) || ''}
      onChange={(e) => update({ [key]: e.target.value, offset: null })}
    >
      {options.map(([value, name]) => (
        <option key={value} value={value}>
          {name}
        </option>
      ))}
    </select>
  );
  const close = () => update({ list: null });
  const body = (
    <>
      <div className={css.top}>
        <h2 id="session-list-heading">{coach || (full ? 'All coaches' : counted(count, 'session'))}</h2>
        {full ? (
          <button onClick={close} aria-label="Close session list">
            <X size={18} />
          </button>
        ) : (
          <button onClick={() => update({ list: 'expanded' })}>
            <Maximize2 size={15} /> Expand list
          </button>
        )}
      </div>
      <p>Session details on the left · Checklist evidence on the right</p>
      <div className={css.top}>
        <nav aria-label="Session list type">
          {['PR', 'MCM'].map((k) => (
            <Link {...inspectionNav} key={k} to={href({ kind: k, offset: null })} aria-current={kind === k ? 'page' : undefined}>
              {k}
            </Link>
          ))}
        </nav>
        <small>✓ Met · − Partially met · × Not met · E Evidence</small>
      </div>
      <div className={css.totals}>
        {(full || coach) && <Badge>{counted(count, 'session')}</Badge>}
        <Badge>{counted(filtered.filter(hasReport).length, 'AI report')}</Badge>
        <Badge tone="blue">{old ? 'Old Criteria' : 'New Criteria'}</Badge>
        <Badge tone="amber">
          {
            filtered.filter((s) =>
              old
                ? s.old?.metrics.some(([, r]) => r === 'amber' || r === 'red')
                : s.answers.some((a) => a.rag !== 'green'),
            ).length
          }{' '}
          with red or amber
        </Badge>
        {coverage && (
          <>
            <Badge tone="purple">{counted(filtered.filter(hasCalls).length, 'review')} with calls</Badge>
            <Badge tone="green">
              {counted(filtered.filter(withAudio).length, 'review')} with call recordings
            </Badge>
          </>
        )}
      </div>
      <small>
        {count && filtered.every(callSummary)
          ? 'Call counts include only links to the listed sessions.'
          : 'Call links are shown only where session-level data is available.'}
      </small>
      <div className={css.filters}>
        <input
          type="search"
          aria-label="Search session list"
          value={params.get('q') || ''}
          placeholder="Learner, programme or session…"
          onChange={(e) => update({ q: e.target.value, offset: null })}
        />
        {option('outcome', 'Criterion outcome', [
          ['', 'All outcomes'],
          ['green', 'Met'],
          ['amber', 'Partially met'],
          ['red', 'Not met'],
        ])}
        {option('available', 'Report availability', [
          ['', 'All sessions'],
          ['reports', 'With AI reports'],
          ['pending', 'Without AI reports'],
          ['transcript', 'With transcript'],
          ['missing', 'No transcript'],
        ])}
        {option('order', 'Session order', [
          ['', 'Date (newest)'],
          ['oldest', 'Date (oldest)'],
          ['first', 'Reports first'],
          ['learner', 'Learner name'],
        ])}
        {option('links', 'Call links', [
          ['', 'All call links'],
          ['linked', 'With calls'],
          ['recorded', 'With recordings'],
          ['none', 'No linked calls'],
        ])}
      </div>
      {count ? (
        <div className={css.scroll} tabIndex={0} ref={scroller} role="region" aria-label="Session criteria">
          <table className={css.matrix}>
            <thead>
              <tr>
                <th>Date</th>
                <th>Session</th>
                {cols.map((c) => (
                  <th key={c.id} scope="col" aria-label={c.label}>
                    <CriterionColumnHeader label={c.label} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {filtered.slice(offset, offset + limit).map((s) => {
                const info = details(s);
                const calls = callSummary(s);
                const report = hasReport(s);
                const open = (detail: string, criterion?: string) =>
                  href({ record: s.id, detail, criterion: criterion || null });
                return (
                  <tr key={s.id}>
                    <td>
                      {workspace ? <time dateTime={s.date} className={css.sessionDate}>{s.date ? dateLabel(s.date) : 'Date unavailable'}</time> : s.date}
                      <small>UK session</small>
                    </td>
                    <td>
                      {workspace ? <div className={css.sessionIdentity}>
                        <span className={css.sessionKind}>{info?.subject || (s.kind === 'PR' ? 'Progress Review' : 'Monthly Coaching Meeting')}</span>
                        <Link className={css.learnerName} to={open('summary')}>{s.learner || 'View session'}</Link>
                        <p className={css.sessionCoach}><span>Coach</span> {s.coach || 'Not recorded'}</p>
                        <p className={css.sessionProgramme}>{s.programme}</p>
                      </div> : <>
                      <strong>
                        {info?.subject || (s.kind === 'PR' ? 'Progress Review' : 'Monthly Coaching Meeting')}
                      </strong>
                      <p>
                        <Link {...inspectionNav} to={open('summary')}>{s.learner || 'View session'}</Link> · {s.coach}
                      </p>
                      <p>{s.programme}</p>
                      </>}
                      <div className={css.tags}>
                        <Badge tone={s.transcript ? 'purple' : 'amber'}>
                          {s.transcript ? 'Transcript available' : 'No transcript'}
                        </Badge>
                        {!old && <Badge>{s.state}</Badge>}
                        {(all || old) && s.old && (
                          <Badge tone={s.old.rag || 'neutral'}>
                            Old Criteria · {s.old.rag || '—'} · {s.old.score ?? '—'}
                          </Badge>
                        )}
                        <Badge>LMS {s.matched ? 'verified' : 'unverified'}</Badge>
                        {!!calls?.count && (
                          <Badge tone="purple">
                            {counted(calls.count, 'call')} · {calls.recorded} recorded
                          </Badge>
                        )}
                      </div>
                      <div className={css.actions}>
                        {!!calls?.count && <Link {...inspectionNav} className={workspace ? css.callAction : undefined} to={open('calls')}>{workspace && <PhoneCall size={14} aria-hidden="true" />}Open calls ({calls.count})</Link>}
                        <Link {...inspectionNav} className={workspace ? css.sessionAction : undefined} to={open(report ? 'ai-report' : 'summary')}>
                          <ClipboardCheck size={14} />
                          {report
                            ? old
                              ? 'View report'
                              : 'Open ' + s.kind + ' report · ' + s.answers.length + ' criteria'
                            : 'Open session'}
                        </Link>
                        {!team && <ReportDetailsLink session={s} />}
                      </div>
                    </td>
                    {cols.map((c) => {
                      const a = old ? undefined : s.answers.find((v) => v.id === c.id);
                      const rag = old ? s.old?.metrics.find(([k]) => k === c.id)?.[1] : a?.rag;
                      const mark = rag === 'green' || rag === 'amber' || rag === 'red' ? markers[rag] : null;
                      const Icon = mark?.[0];
                      return (
                        <td key={c.id}>
                          {mark && Icon ? (
                            <>
                              <Link
                                {...inspectionNav}
                                className={css.mark}
                                data-rag={rag}
                                title={c.label + ' · ' + mark[1]}
                                aria-label={c.label + ' · ' + mark[1]}
                                to={open('ai-report', c.id)}
                              >
                                <Icon size={15} />
                              </Link>
                              {a?.evidence.some((e) => e.sessionId === s.id) && (
                                <Link
                                  {...inspectionNav}
                                  className={css.mark}
                                  to={open('ai-report', c.id)}
                                  aria-label={'Evidence for ' + c.label}
                                >
                                  E
                                </Link>
                              )}
                            </>
                          ) : (
                            <span aria-label={rag === 'n/a' ? 'Not applicable' : 'Not assessed'}>
                              {rag === 'n/a' ? 'N/A' : '—'}
                            </span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p role="status">No sessions match these filters.</p>
      )}
      <footer className={css.top}>
        <small aria-live="polite">
          {counted(count, 'record')} · page {count ? offset / limit + 1 : 0} of {Math.ceil(count / limit)}
        </small>
        <div className={css.actions}>
          <button type="button" disabled={!offset} onClick={() => update({ offset: String(offset - limit) })}>
            Previous
          </button>
          <button
            type="button"
            disabled={offset + limit >= count}
            onClick={() => update({ offset: String(offset + limit) })}
          >
            Next
          </button>
        </div>
      </footer>
    </>
  );
  return full ? (
    <dialog
      className={`${css.list}${workspace ? ' ' + css.workspaceList : ''}`}
      ref={dialog}
      aria-labelledby="session-list-heading"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      {body}
    </dialog>
  ) : (
    <section className={`${css.list}${workspace ? ' ' + css.workspaceList : ''}`}>{body}</section>
  );
}
