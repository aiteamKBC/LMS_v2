import { useContext } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, Check, Clock3, FileText, Headphones, Phone, UserRound } from 'lucide-react';
import { LiveContext, distinct } from './liveData';
import { dateLabel, type PreviewCall } from './previewData';
import { useHubQuery } from './location';
import { Badge, DateFilters, Empty, Filter, Refresh, ResetFilters } from './ui';
import { ManagerFilters } from './ManagerFilters';
import css from './TeamCallQueue.module.css';

/** Presentation only. CallQueue supplies the existing filtered records. */
export function TeamCallQueue({ records, rows, employees, lecturesOnly }: {
  records: PreviewCall[]; rows: PreviewCall[]; employees: string[]; lecturesOnly: boolean;
}) {
  const { params, update, href } = useHubQuery();
  const live = useContext(LiveContext);
  const links = live?.lectureLinks;
  const recordings = new Map(live?.calls.map(call => [call.id, call.recordings]));
  // Use the complete employee list so call order and filters never change their colours.
  const employeeTones = new Map(employees.map((name, index) => [name, index % 5]));
  return <div className={css.workspace}>
    <div className={css.heading}>
      <h2>Engagement calls · review queue</h2>
      <p>Calls matched to an Engagement agent, newest first. Unanswered calls are not assessable.</p>
    </div>

    <section aria-labelledby="call-employees-heading" className={css.employees}>
      <div className={css.sectionHeading}>
        <div><h3 id="call-employees-heading">Engagement employees</h3><p>Select an employee to filter their calls.</p></div>
        <p><strong>{records.length} matched calls</strong> · {records.filter(row => row.answered).length} answered · {employees.length} matched employees · All time</p>
      </div>
      <div className={css.employeeGrid}>
        {employees.map(name => {
          const selected = records.filter(row => row.employee === name);
          const answered = selected.filter(row => row.answered);
          const evidence = selected.flatMap(row => recordings.get(row.id) ?? []);
          const rated = live ? evidence.filter(item => item.rating && item.rating !== 'Not rated').length
            : answered.filter(row => row.rating !== 'Not rated').length;
          const bad = live ? evidence.filter(item => item.rating === 'Bad').length : selected.filter(row => row.rating === 'Bad').length;
          const active = params.get('employee') === name;
          return <button type="button" key={name} className={`${css.employee} ${css.employeeTone}`}
            data-employee-tone={employeeTones.get(name)} aria-pressed={active}
            onClick={() => update({ employee: active ? null : name })}>
            <span className={css.employeeIdentity}>
              <span className={css.avatar}><UserRound size={18} aria-hidden="true" /></span>
              <span><strong>{name}</strong><small>{selected[0]?.line || 'No line'}</small></span>
            </span>
            <span className={css.employeeCounts}>
              <span><b>{selected.length}</b><small>Matched calls</small></span>
              <span><b>{answered.length}</b><small>Answered</small></span>
            </span>
            <span className={css.employeeReviews}>
              <span>AI-rated recordings <b>{rated}</b>{bad > 0 && <span className={css.concern}> · {bad} rated bad</span>}</span>
              <span>Signed human reviews <b>{selected.filter(row => row.review === 'Signed').length}</b></span>
            </span>
            <span className={css.employeeAction}>{active ? <><Check size={15} aria-hidden="true" />Selected</> : <>View calls <ArrowUpRight size={15} aria-hidden="true" /></>}</span>
          </button>;
        })}
      </div>
    </section>

    <div className={css.filters}>
      <ManagerFilters extraKeys={['line', 'callReview', 'rating', 'transcript', 'lectureCalls']} leading={<>
        <div className={css.primaryField}><Filter name="employee" label="Employee" all="All employees" options={employees} /></div>
        <div className={css.primaryField}><Filter name="answered" label="Answered" all="All calls" options={[
          ['true', 'Answered'], ['false', 'Not answered'],
        ]} /></div>
        <ResetFilters /><Refresh />
      </>}>
        <div className={css.fields}>
          <Filter name="line" label="Telephone line" all="All lines"
            options={live ? distinct(records.map(call => call.line)) : ['Line 01', 'Line 02', 'Line 03', 'Line 04']} />
          <Filter name="callReview" label="Human review" all="Any" options={['Not started', 'Signed']} />
          <Filter name="rating" label="AI analysis" all="Any" options={['Excellent', 'Good', 'Bad', 'Not rated']} />
          <Filter name="transcript" label="Transcript" all="Any" options={[
            ['true', 'Ready'], ['false', 'Unavailable'],
          ]} />
          <DateFilters prefix="Call date" />
        </div>
        {live && <label className={css.teachingFilter}>
          <input type="checkbox" checked={lecturesOnly} disabled={!links && !lecturesOnly}
            onChange={event => update({ lectureCalls: event.target.checked ? '1' : null })} />
          Live Teaching only {links && '(' + records.filter(row => links.byCall.has(row.id)).length + ')'}
        </label>}
      </ManagerFilters>
    </div>
    {live && !links && <p role="status" className={css.sourceStatus}>
      {links === null ? 'Live Teaching links are unavailable. Refresh to try again.' : 'Checking Live Teaching links…'}
    </p>}

    <div className={css.sectionHeading}>
      <div><h3>{lecturesOnly && !links ? 'Live Teaching' : <>{rows.length} call{rows.length === 1 ? '' : 's'}</>}</h3>
        <p>Open a call to see its available evidence and review status.</p></div>
      <p>{live ? 'Matched calls' : 'Sample records'} · UK time</p>
    </div>
    {lecturesOnly && !links ? null : rows.length ? <div className={css.calls}>
      {rows.map(row => {
        const recordingCount = live ? recordings.get(row.id)?.length ?? 0 : Number(row.answered);
        return <Link key={row.id} className={`${css.call} ${css.employeeTone}`} data-employee-tone={employeeTones.get(row.employee)}
          to={href({ record: row.id, detail: 'summary' })}
          aria-label={`Open call ${row.id} by ${row.employee}`}>
          <div className={css.callIdentity}>
            <span className={css.callIcon}><Phone size={19} aria-hidden="true" /></span>
            <div>
              <div className={css.callTitle}><h3>{row.employee}</h3><Badge tone={row.answered ? 'green' : 'neutral'}>{row.answered ? 'Answered' : 'Not answered'}</Badge></div>
              <p>{row.date ? dateLabel(row.date) : 'Date unavailable'}{row.time && ` · ${row.time} UK`}</p>
              <div className={css.callMeta}><span><Clock3 size={14} aria-hidden="true" />Duration {row.duration}</span><span>{row.line || 'No line'}</span></div>
              <small>Call ID: {row.id}</small>
              {links?.byCall.has(row.id) && <Badge tone="purple">Live Teaching · {links.byCall.get(row.id)?.length}</Badge>}
            </div>
          </div>
          <div className={css.evidence}>
            <span className={css.label}>Recording & transcript</span>
            <span><Headphones size={16} aria-hidden="true" />{recordingCount ? `${recordingCount} recording${recordingCount === 1 ? '' : 's'}` : 'No recording'}</span>
            <span className={row.transcript ? css.available : css.unavailable}><FileText size={16} aria-hidden="true" />{row.transcript ? 'Transcript ready' : 'No transcript'}</span>
          </div>
          <div className={css.review}>
            <div><span className={css.label}>AI rating</span><span className={css.ratings}>
              {row.rating.split(', ').map(rating => <Badge key={rating} tone={{ Excellent: 'green', Good: 'blue', Bad: 'red', 'Not rated': 'neutral' }[rating]}>{rating}</Badge>)}
            </span></div>
            <div><span className={css.label}>Human review</span><Badge tone={row.review === 'Signed' ? 'green' : 'neutral'}>{row.review}</Badge></div>
          </div>
          <span className={css.openCall}>Open call <ArrowUpRight size={16} aria-hidden="true" /></span>
        </Link>;
      })}
    </div> : <Empty>{live ? 'Try changing the filters or refreshing the call list.' : undefined}</Empty>}
  </div>;
}
