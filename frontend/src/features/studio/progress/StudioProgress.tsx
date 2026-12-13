import { StudioLoading } from '../shared/StudioLoading';
import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import { StudioRecordLink } from '../record/StudioRecordLink';
import type { ReactNode } from 'react';
import type { ProgressMetric } from '@/api/learnerMetrics';
import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';
import { dashboardOverview } from '@/api/dashboardTabs';
import { useLearnerMetrics } from '@/hooks/useLearnerMetrics';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { hoursText, officialHoursPresentation } from '@/pages/learner/progress/officialHoursPresentation';
import type { StudioLearnerIdentity } from '../learning/useStudioLearning';
import { studioStatusLabel } from '../learning/model';

export const studioCard = 'rounded-2xl border border-[var(--studio-border)] bg-[var(--studio-surface)] p-5 text-[var(--studio-text)] sm:p-6';
const number = (value: number) => value.toLocaleString('en-GB', { maximumFractionDigits: 4 });
const studioHours = (value: number | null | undefined) => value == null ? 'Unavailable' : `${number(value)} h`;

export function ProgressCount({ metric, label }: { metric: Pick<ProgressMetric, 'completed' | 'total' | 'percent'>; label: string }) {
  return <div aria-label={label}>
    <p className="text-sm text-[var(--studio-text-muted)]">{label}</p>
    <strong className="mt-1 block text-2xl">{metric.percent == null ? 'Unavailable' : `${number(metric.percent)}%`}</strong>
    {metric.completed != null && metric.total != null && <p className="mt-2 text-sm">{metric.completed} of {metric.total} complete · {metric.total - metric.completed} remaining</p>}
    {metric.percent != null && <div role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={metric.percent} className="mt-3 h-2 w-full overflow-hidden rounded-full bg-[var(--studio-progress-track)]"><span className="block h-full rounded-full bg-[var(--studio-accent-strong)]" style={{ width: `${metric.percent}%` }} /></div>}
  </div>;
}

export function ReadState({ loading, error, retry, children }: { loading: boolean; error: string; retry: () => void; children: ReactNode }) {
  if (error) return <div role="alert" className={studioCard}><p>{error}</p><button type="button" className="mt-3 rounded-lg bg-[var(--studio-accent-surface)] px-4 py-2" onClick={retry}>Try again</button></div>;
  if (loading) return <StudioLoading label="Loading progress…" />;
  return <>{children}</>;
}

export function StudioProgressSummary({ identity }: { identity: StudioLearnerIdentity }) {
  const metrics = useLearnerMetrics(identity.kind, identity.id);
  const hours = officialHoursPresentation(metrics.data, metrics.loading, metrics.error);
  return <ReadState loading={metrics.loading} error={metrics.error} retry={metrics.refresh}>
    {metrics.data && <section className={studioCard} aria-label="Programme progress summary">
      <div className="grid gap-5 md:grid-cols-3">
        <ProgressCount label="Programme activities" metric={metrics.data.programme} />
        <div><p className="text-sm text-[var(--studio-text-muted)]">KSB evidence points</p><strong className="mt-1 block text-2xl">{metrics.data.ksb.percent == null ? 'Unavailable' : `${number(metrics.data.ksb.percent)}%`}</strong><p className="mt-2 text-sm">{metrics.data.ksb.total == null ? 'Evidence details unavailable' : `${metrics.data.ksb.completed} of ${metrics.data.ksb.total} points achieved`}</p></div>
        <div><p className="text-sm text-[var(--studio-text-muted)]">Actual OTJH · accepted hours</p><strong className="mt-1 block text-2xl">{hoursText(hours, 'actual', studioHours)}</strong><p className="mt-2 text-sm">Programme planned: {hoursText(hours, 'planned', studioHours)}</p></div>
      </div>
    </section>}
  </ReadState>;
}

export function StudioKsbProgress({ identity }: { identity: StudioLearnerIdentity }) {
  const metrics = useLearnerMetrics(identity.kind, identity.id);
  const metric = metrics.data?.ksb;
  return <ReadState loading={metrics.loading} error={metrics.error} retry={metrics.refresh}>
    <section className={studioCard} aria-labelledby="studio-ksb-heading">
      <h2 id="studio-ksb-heading" className="text-xl font-semibold">Knowledge, skills and behaviours</h2>
      <p className="mt-2 text-sm text-[var(--studio-text-muted)]">Accepted evidence points across programme activities. A curriculum mapping alone does not mean a KSB has been achieved.</p>
      <p className="mt-4 font-semibold">{metric?.total == null ? 'KSB evidence is unavailable.' : `${metric.completed} of ${metric.total} points achieved · ${metric.percent ?? 'Unavailable'}${metric.percent == null ? '' : '%'}`}</p>
      {(['K', 'S', 'B', 'other'] as const).map(type => {
        const codes = metric?.codes?.filter(item => type === 'other' ? !/^[KSB]/i.test(item.code) : item.code.toUpperCase().startsWith(type)) ?? [];
        if (!codes.length) return null;
        return <section key={type} className="mt-6" aria-label={{ K: 'Knowledge', S: 'Skills', B: 'Behaviours', other: 'Other mapped codes' }[type]}>
          <h3 className="mb-3 font-semibold">{{ K: 'Knowledge', S: 'Skills', B: 'Behaviours', other: 'Other mapped codes' }[type]}</h3>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{codes.map(code => <article key={code.code} className="rounded-xl border border-[var(--studio-border)] p-4">
            <div className="flex justify-between gap-3"><strong>{code.code}</strong><span>{code.percent == null ? 'Unavailable' : `${number(code.percent)}%`}</span></div>
            <p className="mt-2 text-sm">{code.completed} of {code.total} points achieved</p><p className="mt-1 text-sm text-[var(--studio-text-muted)]">{code.total - code.completed} points outstanding</p>
          </article>)}</div>
        </section>;
      })}
      {!metric?.codes?.length && <p className="mt-4 text-sm">No KSB breakdown is available.</p>}
    </section>
  </ReadState>;
}

export function StudioHoursProgress({ identity }: { identity: StudioLearnerIdentity }) {
  const overview = useLiveLearnerRead(identity.kind, identity.id, true, dashboardOverview.read, dashboardOverview.peek);
  return <ReadState loading={overview.loading} error={overview.error} retry={overview.refresh}>
    <section className={studioCard} aria-labelledby="studio-hours-heading">
      <h2 id="studio-hours-heading" className="text-xl font-semibold">Off-the-job learning hours</h2>
      <p className="mt-2 text-sm text-[var(--studio-text-muted)]">Monthly reporting uses the existing accepted-hours record. Activity timer duration and submitted hours are not automatically accepted OTJH.</p>
      <p className="mt-4 font-semibold">Target to date: {studioHours(overview.data?.metrics.otjh.targetToDate)}</p>
      {overview.data?.hours.months.length ? <div className="mt-5 overflow-x-auto"><table className="w-full min-w-[480px] text-left text-sm">
        <caption className="sr-only">Canonical monthly OTJH reporting, in hours</caption>
        <thead><tr>{['Month', 'Target', 'Submitted', 'Accepted'].map(label => <th className="p-3 !bg-[var(--studio-accent-surface)] !text-[var(--studio-text)]" key={label}>{label}</th>)}</tr></thead>
        <tbody>{overview.data.hours.months.map(month => <tr className="border-b border-[var(--studio-border)] !bg-[var(--studio-surface)]" key={month.key}><th className="p-3 font-medium">{month.key}</th><td className="p-3">{studioHours(month.target)}</td><td className="p-3">{studioHours(month.submitted)}</td><td className="p-3">{studioHours(month.completed)}</td></tr>)}</tbody>
      </table></div> : <p className="mt-4">No monthly hours are available.</p>}
    </section>
  </ReadState>;
}

export function StudioActivityFacts({ activity }: { activity: CanonicalSelectedWeek['activities'][number] }) {
  return <section className={`${studioCard} mb-4`} aria-label="Assigned activity progress">
    <div className="mb-3 flex flex-wrap items-center gap-3"><StudioRecordLink /><StudioRequiredBadge hours={activity.expectedHours} /></div>
    <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm"><p>Status: <strong>{studioStatusLabel(activity.status)}</strong></p><p>Expected learning: <strong>{studioHours(activity.expectedHours)}</strong></p><p>Actual learning: <strong>{studioHours(activity.actualHours)}</strong></p></div>
    {!!activity.ksbCodes.length && <p className="mt-3 text-sm">Curriculum KSB mappings: {activity.ksbCodes.join(', ')}. Achievement is recorded separately from these mappings.</p>}
  </section>;
}
