import { fetchOverallOtjh } from '@/api/overallOtjh';
import type { OverallOtjh } from '@/api/overallOtjh';
import type { LearnerKind } from '@/api/learnerDetail';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { Panel } from '@/components/ui/Panel';

const noCachedOverall = (): OverallOtjh | undefined => undefined;
const hours = (value: number | null | undefined) => value == null ? '—' : `${value.toLocaleString(undefined, { maximumFractionDigits: 4 })} h`;

export function OverallOtjhSummary({ kind, id }: { kind?: LearnerKind | null; id?: string | null }) {
  const result = useLiveLearnerRead(kind, id, !!kind && !!id, fetchOverallOtjh, noCachedOverall);
  const data = result.data;
  return (
    <Panel>
      <h2 className="text-sm font-semibold">Overall actual OTJ hours</h2>
      {result.error ? (
        <div role="alert" className="mt-2 text-sm">
          <p>{result.error}</p>
          <button type="button" onClick={result.refresh} className="mt-2 underline">Try again</button>
        </div>
      ) : result.loading ? <p role="status" className="mt-2 text-sm">Loading overall hours…</p> : !data || data.status === 'unavailable' ? (
        <p className="mt-2 text-sm">Overall historical hours are not available yet.</p>
      ) : (
        <>
          <p className="mt-2 text-2xl font-semibold">{hours(data.actual_hours)}</p>
          {data.status === 'partial' && <p role="status" className="mt-1 text-sm">Historical hours are still being verified. Verified so far: {hours(data.known_actual_hours)}.</p>}
          <p className="mt-1 text-sm">Programme: {hours(data.programme_actual_hours)} · Historical Free Courses: {hours(data.historical_free_course_hours)}</p>
          <p className="mt-1 text-xs text-foreground-500">Includes accepted historical credit once. Programme targets are shown separately below.</p>
          {data.months.length > 0 && (
            <details className="mt-3">
              <summary className="cursor-pointer text-sm font-medium">Monthly overall hours</summary>
              <div className="mt-2 overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <caption className="sr-only">Verified hours by original reporting month</caption>
                  <thead><tr><th scope="col">Month</th><th scope="col">Programme</th><th scope="col">Historical Free Courses</th><th scope="col">Verified total</th></tr></thead>
                  <tbody>{data.months.map(month => <tr key={month.month}>
                    <th scope="row" className="py-1 font-normal">{month.month}</th>
                    <td>{hours(month.programme_actual_hours)}</td><td>{hours(month.historical_free_course_hours)}</td><td>{hours(month.known_actual_hours)}</td>
                  </tr>)}</tbody>
                </table>
              </div>
            </details>
          )}
        </>
      )}
    </Panel>
  );
}
