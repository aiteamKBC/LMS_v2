// Current unsubscribe preferences — strictly informational. n8n owns these
// records; this tab has no unsubscribe, resubscribe, delete or edit actions.
import { useCallback, useState } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';
import { useToast } from '@/hooks/useToast';
import { DataPanel, Pager, SourceNote } from '../_shared/AdminPage';
import { useAdminData } from '../_shared/useAdminData';
import {
  exportMonthlyEmailUnsubscribes, fetchMonthlyEmailUnsubscribes, type SegmentQuery, type UnsubscribeQuery,
} from '@/api/monthlyLearnerEmails';
import { UnsubscribeTrendChart } from './charts';
import { useDebounced, usePageForFilters } from './hooks';
import { count, dateTime, IDENTITY_LABEL, LEARNER_TYPE_LABEL, monthLabel } from './labels';
import {
  BUTTON_CLASS, FilterSelect, MetricTile, PANEL_CLASS, SearchBox, SectionCard, SortHeader, type SortState,
} from './ui';

const PAGE_SIZE = 25;

export function UnsubscribesTab({ segment, refreshKey }: { segment: SegmentQuery; refreshKey: number }) {
  const toast = useToast();
  const [search, setSearch] = useState('');
  const q = useDebounced(search.trim());
  const [month, setMonth] = useState('');
  const [sort, setSort] = useState<SortState>({ key: 'unsubscribedAt', dir: 'desc' });
  const [page, setPage] = usePageForFilters(JSON.stringify({ segment, q, month, sort }));
  const [exporting, setExporting] = useState(false);

  // The campaign month does not apply here: an unsubscribe is filtered by the
  // month it was made, which is a different question.
  const { month: _campaignMonth, ...segmentWithoutMonth } = segment;
  const query: UnsubscribeQuery = {
    ...segmentWithoutMonth, month, q, sort: sort.key, dir: sort.dir, page, pageSize: PAGE_SIZE,
  };
  const queryKey = JSON.stringify(query);
  const { data, loading, error, reload } = useAdminData(
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useCallback(() => fetchMonthlyEmailUnsubscribes(query), [queryKey]),
    [queryKey, refreshKey],
  );

  const runExport = async () => {
    setExporting(true);
    try {
      await exportMonthlyEmailUnsubscribes(query);
      toast.success('Export ready', `${count(data?.count ?? 0)} current unsubscribe records exported to CSV.`);
    } catch (err) {
      toast.error('Could not export unsubscribes', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setExporting(false);
    }
  };

  const rows = data?.results ?? [];
  const trendMonths = data?.trend.map(point => point.month) ?? [];

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 md:gap-4 sm:grid-cols-3">
        <MetricTile label="Current unsubscribe records (all)" value={count(data?.totalCurrent)} icon="ri-user-unfollow-line"
          sub="Every retained record, before filters; records, not people" />
        <MetricTile label="Matching these filters" value={count(data?.count)} icon="ri-filter-3-line" />
        <MetricTile label="Without a canonical learner ID" value={count(data?.unmappedCurrent)} icon="ri-alert-line"
          sub="Legacy identities that could not be mapped" />
      </div>

      {/* A by-month chart only says something once records span two or more months. */}
      {data && data.trend.length >= 2 && (
        <SectionCard
          title="Unsubscribes by month"
          description="Retained records by the month (Europe/London) they were made. Resubscribed learners drop out, so this is not a full history."
        >
          <UnsubscribeTrendChart trend={data.trend} />
        </SectionCard>
      )}
      {data && data.trend.length === 1 && (
        <p className="px-1 text-[11px] text-foreground-500">
          All {count(data.trend[0].count)} matching records were made in {monthLabel(data.trend[0].month, 'long')}.
        </p>
      )}

      <div className={`${PANEL_CLASS} flex flex-col gap-3 p-3 md:p-4 lg:flex-row lg:items-end`}>
        <SearchBox value={search} onChange={setSearch} placeholder="Learner name, email or learner ID" />
        <FilterSelect label="Unsubscribed in" value={month} onChange={setMonth}>
          <option value="">Any month</option>
          {trendMonths.slice().reverse().map(value => <option key={value} value={value}>{monthLabel(value, 'long')}</option>)}
        </FilterSelect>
        <button type="button" onClick={runExport} disabled={exporting || !data || data.count === 0} className={BUTTON_CLASS}>
          <AppIcon className={exporting ? 'ri-loader-4-line animate-spin' : 'ri-download-2-line'} aria-hidden="true"></AppIcon>
          {exporting ? 'Exporting…' : 'Export CSV'}
        </button>
      </div>

      <DataPanel
        loading={loading && !data}
        error={error}
        empty={rows.length === 0}
        emptyMessage="No current unsubscribe preferences match these filters."
        emptyIcon="ri-user-unfollow-line"
        onRetry={reload}
      >
        <div className={`${PANEL_CLASS} overflow-hidden`}>
          <div className="overflow-x-auto">
            <table className="w-full text-[13px]">
              <caption className="sr-only">Current monthly learner email unsubscribe preferences</caption>
              <thead>
                <tr className="border-b border-foreground-400/50">
                  <SortHeader label="Learner" sortKey="learner" sort={sort} onSort={setSort} />
                  <SortHeader label="Unsubscribed email" sortKey="email" sort={sort} onSort={setSort} />
                  <SortHeader label="Unsubscribed at" sortKey="unsubscribedAt" sort={sort} onSort={setSort} />
                  <SortHeader label="Identity source" sortKey="identitySource" sort={sort} onSort={setSort} />
                  <SortHeader label="Current programme / cohort" sortKey="programme" sort={sort} onSort={setSort} />
                  <SortHeader label="Current type" sortKey="learnerType" sort={sort} onSort={setSort} />
                </tr>
              </thead>
              <tbody>
                {rows.map(row => (
                  <tr key={`${row.email}-${row.learnerId ?? 'unmapped'}`} className="border-b border-background-100/50 transition-smooth hover:bg-primary-50/40">
                    <td className="px-4 py-2.5">
                      {row.learnerId == null ? (
                        <p className="font-medium italic text-foreground-500">Unmapped historical identity</p>
                      ) : (
                        <>
                          <p className="max-w-[220px] truncate font-medium text-foreground-800">{row.learnerName || '—'}</p>
                          <p className="text-[10px] text-foreground-400">ID {row.learnerId}</p>
                        </>
                      )}
                    </td>
                    <td className="px-4 py-2.5"><p className="max-w-[240px] truncate text-[12px] text-foreground-700">{row.email}</p></td>
                    <td className="whitespace-nowrap px-4 py-2.5 text-[11px] text-foreground-500">{dateTime(row.unsubscribedAt)}</td>
                    <td className="px-4 py-2.5 text-[11px] text-foreground-600">{IDENTITY_LABEL[row.identitySource]}</td>
                    <td className="px-4 py-2.5 text-[11px] text-foreground-600">
                      <p className="max-w-[200px] truncate">{row.programme?.name || row.programme?.id || '—'}</p>
                      <p className="max-w-[200px] truncate text-[10px] text-foreground-400">{row.cohort?.name || row.cohort?.id || ''}</p>
                    </td>
                    <td className="px-4 py-2.5 text-[11px] text-foreground-600">{row.learnerType ? LEARNER_TYPE_LABEL[row.learnerType] : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={page} pageSize={PAGE_SIZE} count={data?.count ?? 0} onPage={setPage} />
        </div>
      </DataPanel>

      <SourceNote>
        Current preferences as n8n keeps them, separate from campaign delivery outcomes. Managed by n8n only; nothing here changes them.
      </SourceNote>
    </div>
  );
}
