import { CountryCalendarPanel } from './CountryCalendarPanel';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { showCurriculumAlert } from '@/components/feature/CurriculumSweetAlert';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import { curriculumNavItems } from '@/mocks/navigation';
import {
  fetchCurriculumHolidays,
  fetchEnglandHolidaySyncs,
  refreshEnglandHolidays,
  type CurriculumHoliday,
  type EnglandHolidayChange,
  type EnglandHolidaySync,
  type EnglandHolidaySyncStatus,
} from '@/lib/curriculumApi';
import { cleanText, formatDateLabel, matchesSearch } from '../shared/entities/model';
import {
  EntityEmptyState,
  EntityFilterBar,
  EntityHero,
  EntityTable,
  HeroSecondaryButton,
  InlineError,
  PlainCell,
  StackedCell,
  WorkspacePanel,
} from '../shared/entities/ui';


const GRID = 'grid grid-cols-[minmax(220px,1.4fr)_120px_120px_72px_100px_minmax(120px,1fr)_168px]';

const COLUMNS = [
  { label: 'Holiday' },
  { label: 'Start' },
  { label: 'End' },
  { label: 'Days', align: 'center' as const },
  { label: 'Source' },
  { label: 'Notes' },
  { label: '' },
];

function isBankHoliday(holiday: CurriculumHoliday): boolean {
  return holiday.source === 'gov.uk';
}

function holidayYear(holiday: CurriculumHoliday): string {
  return cleanText(holiday.startDate).slice(0, 4);
}

function inclusiveDays(holiday: CurriculumHoliday): number {
  const start = new Date(holiday.startDate);
  const end = new Date(holiday.endDate || holiday.startDate);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return 0;
  return Math.max(1, Math.round((end.getTime() - start.getTime()) / 86_400_000) + 1);
}

function stampLabel(value: string): string {
  const parsed = new Date(cleanText(value));
  if (Number.isNaN(parsed.getTime())) return 'Never';
  return parsed.toLocaleString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function changeCount(sync: Pick<EnglandHolidaySync, 'added' | 'changed' | 'moved' | 'withdrawn'>): number {
  return (sync.added?.length || 0) + (sync.changed?.length || 0)
    + (sync.moved?.length || 0) + (sync.withdrawn?.length || 0);
}

const SOURCE_LABELS: Record<string, string> = {
  auto: 'Automatic check',
  manual: 'Checked by hand',
  command: 'Checked from the command line',
};

function ChangeRow({ kind, change }: { kind: 'added' | 'moved' | 'changed' | 'withdrawn'; change: EnglandHolidayChange }) {
  const tone = {
    added: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    moved: 'bg-amber-50 text-amber-700 border-amber-200',
    changed: 'bg-sky-50 text-sky-700 border-sky-200',
    withdrawn: 'bg-rose-50 text-rose-700 border-rose-200',
  }[kind];
  const label = { added: 'New', moved: 'Moved', changed: 'Updated', withdrawn: 'Withdrawn' }[kind];

  return (
    <li className="flex flex-wrap items-center gap-2 py-1.5 text-[12px] text-foreground-700">
      <span className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${tone}`}>
        {label}
      </span>
      <span className="font-semibold text-foreground-900">{change.title}</span>
      {kind === 'moved' ? (
        <span className="tabular-nums text-foreground-600">
          {formatDateLabel(change.previousDate || '')} to {formatDateLabel(change.date)}
        </span>
      ) : (
        <span className="tabular-nums text-foreground-600">{formatDateLabel(change.date)}</span>
      )}
      {kind === 'changed' && change.previous?.title && change.previous.title !== change.title && (
        <span className="text-foreground-500">was "{change.previous.title}"</span>
      )}
      {cleanText(change.notes) && <span className="text-foreground-500">({change.notes})</span>}
    </li>
  );
}

export default function CurriculumEnglandHolidaysPage() {
  const [holidays, setHolidays] = useState<CurriculumHoliday[]>([]);
  const [syncs, setSyncs] = useState<EnglandHolidaySync[]>([]);
  const [syncStatus, setSyncStatus] = useState<EnglandHolidaySyncStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [logError, setLogError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [yearFilter, setYearFilter] = useState('');
  const [sourceFilter, setSourceFilter] = useState('');

  /** Reload after an explicit GOV.UK check without reusing the calendar cache. */
  const load = useCallback(async (signal?: AbortSignal, { fresh = false } = {}) => {
    setLoading(true);
    setError(null);
    setLogError(null);
    try {
      const [calendarRows, log] = await Promise.all([
        fetchCurriculumHolidays(signal, { skipCache: fresh, revalidate: !fresh }),
        fetchEnglandHolidaySyncs(signal, 20, { skipCache: fresh }).catch(err => {
          if (!signal?.aborted) {
            setLogError(err instanceof Error ? err.message : 'The GOV.UK check log could not be read.');
          }
          return { status: null as EnglandHolidaySyncStatus | null, results: [] as EnglandHolidaySync[] };
        }),
      ]);
      if (signal?.aborted) return;
      setHolidays(calendarRows.filter(isBankHoliday));
      setSyncs(log.results || []);
      setSyncStatus(log.status || null);
      setLoaded(true);
    } catch (err) {
      if (signal?.aborted) return;
      setError(err instanceof Error ? err.message : 'The bank holidays could not be loaded.');
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const bankHolidays = useMemo(() => holidays.filter(isBankHoliday), [holidays]);
  const today = useMemo(() => new Date().toISOString().slice(0, 10), []);
  const thisYear = today.slice(0, 4);

  const nextHoliday = useMemo(
    () => [...holidays]
      .filter(holiday => cleanText(holiday.startDate) >= today)
      .sort((a, b) => cleanText(a.startDate).localeCompare(cleanText(b.startDate)))[0],
    [holidays, today],
  );

  const years = useMemo(
    () => Array.from(new Set(holidays.map(holidayYear).filter(Boolean))).sort(),
    [holidays],
  );

  const lastChecked = useMemo(() => cleanText(syncStatus?.lastSuccessAt), [syncStatus]);

  const notableSyncs = useMemo(
    () => syncs.filter(sync => sync.status !== 'ok' || changeCount(sync) > 0),
    [syncs],
  );

  const visibleHolidays = useMemo(() => {
    const sorted = [...holidays].sort((a, b) => cleanText(a.startDate).localeCompare(cleanText(b.startDate)));
    return sorted.filter(holiday => {
      if (yearFilter && holidayYear(holiday) !== yearFilter) return false;
      if (sourceFilter === 'gov.uk' && !isBankHoliday(holiday)) return false;
      return matchesSearch(search, [holiday.label, holiday.startDate, holiday.endDate, holiday.notes, holiday.type]);
    });
  }, [holidays, search, sourceFilter, yearFilter]);

  const checkNow = useCallback(async () => {
    setChecking(true);
    try {
      const { summary } = await refreshEnglandHolidays();
      await load(undefined, { fresh: true });
      const moved = changeCount(summary);
      await showCurriculumAlert({
        title: moved ? 'GOV.UK has changed' : 'Nothing has changed',
        text: moved
          ? `${moved} bank holiday${moved === 1 ? '' : 's'} updated from GOV.UK.`
          : `All ${summary.feedCount} bank holidays match what GOV.UK is publishing.`,
        timer: moved ? undefined : 2200,
      });
    } catch (err) {
      await showCurriculumAlert({
        title: 'GOV.UK could not be reached',
        text: err instanceof Error ? err.message : 'The bank holiday feed did not answer. The stored dates are unchanged.',
        icon: 'error',
      });
    } finally {
      setChecking(false);
    }
  }, [load]);

  return (
    <WorkspaceShell
      role="curriculum"
      roleLabel="Curriculum Designer"
      navItems={curriculumNavItems}
      workspaceLabel="Curriculum Studio"
      pageTitle="Holiday Calendars"
      pageSubtitle="Official England bank holidays from GOV.UK"
      userName="Rachel Myers"
      userRole="Curriculum Designer"
    >
      <div className="min-h-full space-y-4 bg-background-50 p-4 sm:p-5 lg:p-6">
        <EntityHero
          eyebrow="Curriculum Studio"
          title="Holiday Calendars"
          description="Only official England bank holidays are shown, using the England and Wales division of GOV.UK."
          loading={loading && !loaded}
          stats={[
            { icon: 'ri-flag-line', label: 'GOV.UK holidays', value: bankHolidays.length },
            { icon: 'ri-calendar-event-line', label: `In ${thisYear}`, value: holidays.filter(holiday => holidayYear(holiday) === thisYear).length },
            {
              icon: 'ri-calendar-check-line',
              label: 'Next holiday',
              value: nextHoliday ? formatDateLabel(nextHoliday.startDate) : '-',
              detail: nextHoliday?.label,
            },
          ]}
          secondaryActions={(
            <HeroSecondaryButton
              icon="ri-refresh-line"
              label={checking ? 'Checking GOV.UK...' : 'Check GOV.UK now'}
              onClick={() => void checkNow()}
              disabled={checking}
            />
          )}
        />

        <CountryCalendarPanel onSynced={() => { void load(undefined, { fresh: true }); }} />

        {error && <InlineError message={error} onRetry={() => void load()} />}

        <WorkspacePanel
          title="GOV.UK updates"
          description={lastChecked
            ? `Last checked ${stampLabel(lastChecked)}. Only official England bank holidays are used.`
            : 'The GOV.UK feed has not recorded a successful check yet.'}
        >
          {logError ? (
            <p className="py-2 text-[13px] text-rose-700">{logError}</p>
          ) : notableSyncs.length === 0 ? (
            <p className="py-2 text-[13px] text-foreground-500">
              {loading && !loaded
                ? 'Reading the check log...'
                : 'No GOV.UK changes recorded. Stored bank holidays match the published feed.'}
            </p>
          ) : (
            <ol className="divide-y divide-background-200">
              {notableSyncs.map(sync => (
                <li key={sync.id} className="py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[12px] font-semibold text-foreground-900">{stampLabel(sync.checkedAt)}</span>
                    <span className="text-[11px] text-foreground-500">
                      {SOURCE_LABELS[sync.source] || sync.source}
                    </span>
                    {sync.status !== 'ok' && (
                      <span className="inline-flex items-center rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-rose-700">
                        Check failed
                      </span>
                    )}
                  </div>
                  {sync.status !== 'ok' ? (
                    <p className="mt-1 text-[12px] text-rose-700">
                      {sync.message || 'GOV.UK could not be reached. The stored dates were left unchanged.'}
                    </p>
                  ) : (
                    <ul className="mt-1">
                      {sync.added.map(change => <ChangeRow key={`a-${change.id}`} kind="added" change={change} />)}
                      {sync.moved.map(change => <ChangeRow key={`m-${change.id}`} kind="moved" change={change} />)}
                      {sync.changed.map(change => <ChangeRow key={`c-${change.id}`} kind="changed" change={change} />)}
                      {sync.withdrawn.map(change => <ChangeRow key={`w-${change.id}`} kind="withdrawn" change={change} />)}
                    </ul>
                  )}
                </li>
              ))}
            </ol>
          )}
        </WorkspacePanel>

        <EntityFilterBar
          search={search}
          onSearch={setSearch}
          placeholder="Search bank holidays..."
          selects={[
            {
              label: 'Source',
              value: sourceFilter,
              onChange: setSourceFilter,
              options: [
                { value: '', label: 'All holidays' },
                { value: 'gov.uk', label: 'GOV.UK' },
              ],
            },
            {
              label: 'Year',
              value: yearFilter,
              onChange: setYearFilter,
              options: [{ value: '', label: 'All years' }, ...years.map(year => ({ value: year, label: year }))],
            },
          ]}
          onReset={() => { setSearch(''); setSourceFilter(''); setYearFilter(''); }}
          summary={loaded
            ? `Showing ${visibleHolidays.length} of ${holidays.length} holidays${lastChecked ? ` - GOV.UK checked ${formatDateLabel(lastChecked)}` : ''}`
            : undefined}
        />

        <EntityTable
          columns={COLUMNS}
          gridClass={GRID}
          rows={visibleHolidays}
          rowKey={holiday => String(holiday.id)}
          loading={loading && !loaded}
          empty={(
            <EntityEmptyState
              icon="ri-flag-line"
              title={holidays.length ? 'No holidays match these filters' : 'No bank holidays stored yet'}
              message={holidays.length
                ? 'Clear a filter, or search for a different holiday.'
                : 'Use Check GOV.UK now to sync the official England feed.'}
            />
          )}
          renderRow={holiday => <>
            <StackedCell primary={holiday.label} secondary="England and Wales" />
            <PlainCell>{formatDateLabel(holiday.startDate)}</PlainCell>
            <PlainCell>{formatDateLabel(holiday.endDate || holiday.startDate)}</PlainCell>
            <PlainCell align="center">{inclusiveDays(holiday)}</PlainCell>
            <PlainCell>GOV.UK</PlainCell>
            <PlainCell>{cleanText(holiday.notes, '-')}</PlainCell>
            <PlainCell align="right">-</PlainCell>
          </>}
        />
      </div>

    </WorkspaceShell>
  );
}
