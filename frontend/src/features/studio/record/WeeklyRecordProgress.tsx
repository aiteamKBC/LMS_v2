import { StudioRequiredBadge } from '../shared/StudioRequiredBadge';
import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';
import { ProgressCount, studioCard } from '../progress/StudioProgress';

type Week = CanonicalSelectedWeek;
const number = (value: number) => value.toLocaleString('en-GB', { maximumFractionDigits: 4 });
const hours = (value: number | null) => value == null ? 'Unavailable' : `${number(value)} h`;

function weeklyKsbPoints(week: Week) {
  const codes = new Map<string, { code: string; total: number; completed: number }>();
  for (const activity of week.activities) {
    for (const code of new Set(activity.ksbCodes)) {
      const item = codes.get(code) ?? { code, total: 0, completed: 0 };
      item.total++;
      if (activity.status === 'completed') item.completed++;
      codes.set(code, item);
    }
  }
  return [...codes.values()].sort((a, b) => a.code.localeCompare(b.code));
}

export function WeeklyRecordSummary({ week }: { week: Week }) {
  const total = week.activities.length;
  const completed = week.activities.filter(activity => activity.status === 'completed').length;
  const codes = weeklyKsbPoints(week);
  const points = codes.reduce((sum, code) => ({ total: sum.total + code.total, completed: sum.completed + code.completed }), { total: 0, completed: 0 });
  return <section className={studioCard} aria-label="Weekly progress summary"><div className="grid gap-5 md:grid-cols-3">
    <ProgressCount label="Week activities" metric={{ total, completed, percent: total ? Math.round(completed / total * 10000) / 100 : null }} />
    <div><p className="text-sm text-[var(--studio-text-muted)]">KSB evidence points</p><strong className="mt-1 block text-2xl">{points.total ? `${number(points.completed / points.total * 100)}%` : 'No mapped points'}</strong><p className="mt-2 text-sm">{points.completed} of {points.total} points achieved</p></div>
    <div><p className="text-sm text-[var(--studio-text-muted)]">Actual OTJH · accepted hours</p><strong className="mt-1 block text-2xl">{hours(week.summary.otjhHours)}</strong><p className="mt-2 text-sm">Week planned: {hours(week.summary.plannedOtjhHours)}</p></div>
  </div></section>;
}

export function WeeklyRecordKsbs({ week }: { week: Week }) {
  const codes = weeklyKsbPoints(week);
  return <section className={studioCard}><h2 className="text-xl font-semibold">Knowledge, skills and behaviours</h2>
    <p className="mt-2 text-sm text-[var(--studio-text-muted)]">Evidence points from activities in the selected week. A mapping alone does not mean a point has been achieved.</p>
    {(['K', 'S', 'B', 'other'] as const).map(type => {
      const items = codes.filter(item => type === 'other' ? !/^[KSB]/i.test(item.code) : item.code.toUpperCase().startsWith(type));
      if (!items.length) return null;
      return <section key={type} className="mt-5"><h3 className="font-semibold">{{ K: 'Knowledge', S: 'Skills', B: 'Behaviours', other: 'Other mapped codes' }[type]}</h3>
        <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{items.map(item => <article key={item.code} className="rounded-xl border border-[var(--studio-border)] p-4"><strong>{item.code}</strong><p className="mt-2 text-sm">{item.completed} of {item.total} points achieved</p></article>)}</div>
      </section>;
    })}
    {!codes.length && <p className="mt-4">No KSB mappings are available for this week.</p>}
  </section>;
}

export function WeeklyRecordHours({ week }: { week: Week }) {
  return <section className={studioCard}><h2 className="text-xl font-semibold">Off-the-job learning hours</h2>
    <p className="mt-2 text-sm text-[var(--studio-text-muted)]">Accepted hours attributed to the selected week. Activity timer duration and submitted hours are not automatically accepted OTJH.</p>
    <p className="mt-4 font-semibold">Accepted this week: {hours(week.summary.otjhHours)}</p>
    {week.activities.length ? <div className="mt-5 overflow-x-auto"><table className="w-full text-left text-sm"><caption className="sr-only">Selected week activity hours</caption>
      <thead><tr>{['Activity', 'Planned', 'Accepted'].map(label => <th key={label} className="p-3 !bg-[var(--studio-accent-surface)] !text-[var(--studio-text)]">{label}</th>)}</tr></thead>
      <tbody>{week.activities.map(activity => <tr key={activity.id} className="border-b border-[var(--studio-border)] !bg-[var(--studio-surface)]"><th className="p-3 font-medium">{activity.title}<span className="ml-2 inline-block"><StudioRequiredBadge hours={activity.expectedHours} /></span></th><td className="whitespace-nowrap p-3">{hours(activity.expectedHours)}</td><td className="whitespace-nowrap p-3">{hours(activity.actualHours)}</td></tr>)}</tbody>
    </table></div> : <p className="mt-4">No activity hours are available for this week.</p>}
  </section>;
}
