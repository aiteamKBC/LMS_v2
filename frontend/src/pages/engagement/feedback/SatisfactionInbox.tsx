import { useCallback, useState } from 'react';
import { feedbackApi, type SatisfactionRow } from '@/api/feedback';
import { positiveId, useFeedbackNavigation, useFeedbackOverlay } from '@/features/feedback/useFeedbackNavigation';
import { useFeedbackTabResource } from '@/features/feedback/useFeedbackTabResource';

const colours = {
  negative: 'bg-rose-50 text-rose-800',
  neutral: 'bg-amber-50 text-amber-900',
  positive: 'bg-emerald-50 text-emerald-800',
};
const states = { open: 'Needs review', reviewed: 'Reviewed', none: 'No action needed' };
const labels = {
  note: 'Comment', problem: 'Issue raised', agreed_action: 'Agreed action',
  tutor_rating: 'Tutor rating', tutor: 'Tutor feedback', coach_rating: 'Coach rating',
  coach: 'Coach feedback', curriculum_rating: 'Curriculum rating', curriculum: 'Curriculum feedback',
};
const date = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Europe/London' });
const control = 'rounded-lg border border-foreground-200 bg-background-50 px-3 py-2 text-sm font-semibold text-primary-800 disabled:opacity-50';

function Source({ row }: { row: SatisfactionRow }) {
  return <span>{row.viaCall ? 'Call' : 'Without a call'} · Case #{row.caseId}</span>;
}

function Rating({ row }: { row: SatisfactionRow }) {
  return <span className={'inline-flex rounded-md px-2 py-1 font-semibold capitalize ' + colours[row.classification]}>
    {row.classification} · {row.rating}/5 ({row.percentage}%)
  </span>;
}

function Problem({ error, retry }: { error: string; retry: () => void }) {
  return <p role="alert" className="p-4 text-rose-800">{error} <button className="underline" onClick={retry}>Refresh</button></p>;
}

function Review({ id, back, changed }: { id: number; back: () => void; changed: () => void }) {
  const load = useCallback(() => feedbackApi.satisfactionDetail(id), [id]);
  const { data, error, reload } = useFeedbackTabResource(load, true, 0, String(id));
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  async function update() {
    if (!data || busy || data.status === 'none') return;
    setBusy(true);
    try {
      await feedbackApi.reviewSatisfaction(id, data.status === 'open' ? 'reviewed' : 'open', data.version);
      changed();
      reload();
    } catch (e) {
      setFailure(e instanceof Error ? e.message : 'Unable to update the follow-up.');
    } finally {
      setBusy(false);
    }
  }
  return <article className="space-y-5 rounded-xl border border-foreground-200 bg-background-50 p-5 text-sm">
    <button className={control} onClick={back}>← Back to satisfaction</button>
    {error ? <Problem error={error} retry={reload} /> : !data ? <p role="status">Loading response…</p> : <>
      <div className="space-y-2">
        <h2 className="text-xl font-bold">Satisfaction · <Source row={data} /></h2>
        <p>{date.format(new Date(data.completedAt))} UK time · {states[data.status]}</p>
        <Rating row={data} />
      </div>
      <dl className="max-w-3xl space-y-4">
        {Object.entries(labels).map(([key, label]) => {
          const value = data.answers[key];
          return value == null || value === '' ? null : <div key={key}>
            <dt className="font-bold">{label}</dt>
            <dd className="mt-1 whitespace-pre-wrap break-words leading-6">{value}{key.endsWith('_rating') && '/5'}</dd>
          </div>;
        })}
      </dl>
      {data.reviewedAt && <p>Reviewed on {date.format(new Date(data.reviewedAt))} UK time</p>}
      {failure ? <Problem error={failure} retry={() => { setFailure(''); reload(); }} />
        : data.status !== 'none' && <button onClick={update} disabled={busy} className={control}>
          {busy ? 'Saving…' : data.status === 'open' ? 'Mark as reviewed' : 'Reopen follow-up'}
        </button>}
    </>}
  </article>;
}

export function SatisfactionInbox() {
  const { params, change, open } = useFeedbackNavigation();
  const id = positiveId(params.get('satisfactionId'));
  const close = useFeedbackOverlay(id !== null, 'satisfactionId');
  const page = positiveId(params.get('satPage')) ?? 1;
  const source = params.get('satSource') || 'all';
  const band = params.get('satBand') || 'all';
  const status = params.get('satStatus') || 'all';
  const [revision, setRevision] = useState(0);
  const query = new URLSearchParams({ page: String(page), source, band, status }).toString();
  const load = useCallback(() => feedbackApi.satisfaction(query), [query]);
  const { data, error, reload } = useFeedbackTabResource(load, !id, revision, query);
  if (id) return <Review key={id} id={id} back={close} changed={() => setRevision(value => value + 1)} />;

  function filter(label: string, key: string, value: string, options: Record<string, string>) {
    return <label className="flex flex-col gap-1 text-xs font-semibold">{label}
      <select value={value} className={control} onChange={e => change({ [key]: e.target.value, satPage: null })}>
        {Object.entries(options).map(([k, title]) => <option key={k} value={k}>{title}</option>)}
      </select>
    </label>;
  }
  return <section aria-label="Learner satisfaction" className="rounded-xl border border-foreground-200 bg-background-50 p-5 text-sm">
    <h2 className="text-xl font-bold">Learner satisfaction</h2>
    <p className="mt-1 text-foreground-600">Communication Centre · Completed responses assigned to you</p>
    <div className="my-5 flex flex-wrap items-end gap-3">
      {filter('Source', 'satSource', source, { all: 'All sources', call: 'Call', without: 'Without a call' })}
      {filter('Classification', 'satBand', band, { all: 'All ratings', negative: 'Negative', neutral: 'Neutral', positive: 'Positive' })}
      {filter('Follow-up', 'satStatus', status, { all: 'All responses', open: 'Needs review', reviewed: 'Reviewed' })}
      <button className={control} onClick={reload}>Refresh</button>
    </div>
    {error ? <Problem error={error} retry={reload} /> : !data ? <p role="status">Loading satisfaction…</p> : <>
      <p aria-live="polite"><strong>{data.total} responses · {data.open} to review</strong> · {data.negative} negative · {data.neutral} neutral · {data.positive} positive</p>
      <p className="mt-1 text-xs text-foreground-600">Scores run from 1/5 (0%) to 5/5 (100%). Dates use UK time.
        {data.importedAt && ' Latest import in view ' + date.format(new Date(data.importedAt)) + '.'}</p>
      <ul className="mt-4 divide-y divide-foreground-200 border-y border-foreground-200">
        {data.items.map(row => <li key={row.id}>
          <button onClick={() => open({ satisfactionId: row.id })}
            className="grid w-full items-center gap-2 px-2 py-4 text-left hover:bg-primary-50 sm:grid-cols-2 xl:grid-cols-4">
            <span className="font-semibold text-primary-800"><Source row={row} /></span>
            <span>{date.format(new Date(row.completedAt))}</span>
            <span><Rating row={row} /></span>
            <span className="flex items-center justify-between gap-2">{states[row.status]}<span aria-hidden="true">→</span></span>
          </button>
        </li>)}
      </ul>
      {!data.items.length && <p className="py-5">No assigned responses on this page.</p>}
      <div className="mt-4 flex items-center justify-end gap-3">
        <button className={control} disabled={page <= 1} onClick={() => change({ satPage: page - 1 })}>Previous</button>
        <span>Page {page}</span>
        <button className={control} disabled={page * data.pageSize >= data.total} onClick={() => change({ satPage: page + 1 })}>Next</button>
      </div>
    </>}
  </section>;
}
