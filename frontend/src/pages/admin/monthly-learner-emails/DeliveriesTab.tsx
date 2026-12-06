import { useCallback, useState } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';
import { useToast } from '@/hooks/useToast';
import { DataPanel, Pager } from '../_shared/AdminPage';
import { useAdminData } from '../_shared/useAdminData';
import {
  exportMonthlyEmailDeliveries, fetchMonthlyEmailDeliveries, type DeliveryQuery, type DeliveryRow, type SegmentQuery,
} from '@/api/monthlyLearnerEmails';
import {
  count, dateTime, IDENTITY_LABEL, LEARNER_TYPE_LABEL, monthLabel, OPEN_LABEL, OPEN_TONE, STATUS_LABEL, STATUS_TONE,
} from './labels';
import { usePageForFilters, useDebounced } from './hooks';
import { Badge, BUTTON_CLASS, FilterSelect, PANEL_CLASS, SearchBox, SortHeader, type SortState } from './ui';

const PAGE_SIZE = 25;

export function DeliveriesTab({ segment, refreshKey }: { segment: SegmentQuery; refreshKey: number }) {
  const toast = useToast();
  const [search, setSearch] = useState('');
  const q = useDebounced(search.trim());
  const [status, setStatus] = useState('');
  const [opened, setOpened] = useState('');
  const [unsubscribed, setUnsubscribed] = useState('');
  const [sort, setSort] = useState<SortState>({ key: 'sentAt', dir: 'desc' });
  const [exporting, setExporting] = useState(false);

  // Any filter or sort change returns to the first page.
  const [page, setPage] = usePageForFilters(JSON.stringify({ segment, q, status, opened, unsubscribed, sort }));

  const query: DeliveryQuery = {
    ...segment, q, status, opened, unsubscribed, sort: sort.key, dir: sort.dir, page, pageSize: PAGE_SIZE,
  };
  const queryKey = JSON.stringify(query);
  const { data, loading, error, reload } = useAdminData(
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useCallback(() => fetchMonthlyEmailDeliveries(query), [queryKey]),
    [queryKey, refreshKey],
  );

  const runExport = async () => {
    setExporting(true);
    try {
      await exportMonthlyEmailDeliveries(query);
      toast.success('Export ready', `${count(data?.count ?? 0)} deliveries exported to CSV.`);
    } catch (err) {
      toast.error('Could not export deliveries', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setExporting(false);
    }
  };

  const filtered = !!(q || status || opened || unsubscribed);
  const rows = data?.results ?? [];

  return (
    <div className="space-y-4">
      <div className={`${PANEL_CLASS} flex flex-col gap-3 p-3 md:p-4`}>
        <div className="flex flex-col gap-3 lg:flex-row lg:items-end">
          <SearchBox value={search} onChange={setSearch} placeholder="Learner name, recipient email or learner ID" />
          <FilterSelect label="Delivery outcome" value={status} onChange={setStatus}>
            <option value="">Any outcome</option>
            {(Object.keys(STATUS_LABEL) as (keyof typeof STATUS_LABEL)[]).map(key => (
              <option key={key} value={key}>{STATUS_LABEL[key]}</option>
            ))}
          </FilterSelect>
          <FilterSelect label="Opens" value={opened} onChange={setOpened}>
            <option value="">Any</option>
            <option value="opened">Opened</option>
            <option value="not_opened">Not opened (tracked)</option>
            <option value="not_tracked">Not tracked</option>
          </FilterSelect>
          <FilterSelect label="Unsubscribe (current)" value={unsubscribed} onChange={setUnsubscribed}>
            <option value="">Any</option>
            <option value="yes">Currently unsubscribed</option>
            <option value="no">Not unsubscribed</option>
          </FilterSelect>
          <button type="button" onClick={runExport} disabled={exporting || !data || data.count === 0} className={BUTTON_CLASS}>
            <AppIcon className={exporting ? 'ri-loader-4-line animate-spin' : 'ri-download-2-line'} aria-hidden="true"></AppIcon>
            {exporting ? 'Exporting…' : 'Export CSV'}
          </button>
        </div>
        <p className="text-[11px] text-foreground-400" aria-live="polite">
          {data ? `${count(data.count)} deliveries${segment.month ? ` in ${monthLabel(segment.month, 'long')}` : ''}` : 'Loading deliveries…'}
          {' · '}Export includes every matching delivery, not only this page.
        </p>
        <p className="text-[11px] text-foreground-400">
          &ldquo;Currently unsubscribed&rdquo; matches this historical address or the learner ID, as n8n does. Eligibility for a future campaign is checked against the learner&rsquo;s current email, which may differ.
        </p>
      </div>

      <DataPanel
        loading={loading && !data}
        error={error}
        empty={rows.length === 0}
        emptyMessage={filtered ? 'No deliveries match these filters.' : 'No deliveries are recorded for this month.'}
        emptyIcon="ri-mail-line"
        onRetry={reload}
      >
        <div className={`${PANEL_CLASS} overflow-hidden`}>
          <div className="overflow-x-auto">
            <table className="w-full text-[13px]">
              <caption className="sr-only">Monthly learner email deliveries</caption>
              <thead>
                <tr className="border-b border-foreground-400/50">
                  <SortHeader label="Learner" sortKey="learner" sort={sort} onSort={setSort} />
                  <SortHeader label="Recipient email (historical)" sortKey="email" sort={sort} onSort={setSort} />
                  <SortHeader label="Current programme / cohort" sortKey="programme" sort={sort} onSort={setSort} />
                  <SortHeader label="Current type" sortKey="learnerType" sort={sort} onSort={setSort} />
                  <SortHeader label="Outcome" sortKey="status" sort={sort} onSort={setSort} />
                  <SortHeader label="Sent" sortKey="sentAt" sort={sort} onSort={setSort} />
                  <SortHeader label="Attempts" sortKey="attempts" sort={sort} onSort={setSort} align="right" />
                  <SortHeader label="Opens" sortKey="opens" sort={sort} onSort={setSort} />
                  <SortHeader label="First / last open" sortKey="lastOpen" sort={sort} onSort={setSort} />
                  <SortHeader label="Currently unsubscribed" sort={sort} onSort={setSort} />
                </tr>
              </thead>
              <tbody>
                {rows.map(row => <DeliveryTableRow key={row.deliveryId} row={row} />)}
              </tbody>
            </table>
          </div>
          <Pager page={page} pageSize={PAGE_SIZE} count={data?.count ?? 0} onPage={setPage} />
        </div>
      </DataPanel>
    </div>
  );
}

function DeliveryTableRow({ row }: { row: DeliveryRow }) {
  const unmapped = row.learnerId == null;
  return (
    <tr className="border-b border-background-100/50 transition-smooth hover:bg-primary-50/40">
      <td className="px-4 py-2.5">
        {unmapped ? (
          <>
            <p className="font-medium italic text-foreground-500">Unmapped historical delivery</p>
            <p className="text-[10px] text-foreground-400">No canonical learner ID · {IDENTITY_LABEL[row.identitySource]}</p>
          </>
        ) : (
          <>
            <p className="max-w-[220px] truncate font-medium text-foreground-800">{row.learnerName || '—'}</p>
            <p className="text-[10px] text-foreground-400">ID {row.learnerId} · {IDENTITY_LABEL[row.identitySource]}</p>
          </>
        )}
      </td>
      <td className="px-4 py-2.5"><p className="max-w-[240px] truncate text-[12px] text-foreground-700">{row.recipientEmail}</p></td>
      <td className="px-4 py-2.5 text-[11px] text-foreground-600">
        <p className="max-w-[200px] truncate">{row.programme?.name || row.programme?.id || (unmapped ? '—' : 'No current programme')}</p>
        <p className="max-w-[200px] truncate text-[10px] text-foreground-400">{row.cohort?.name || row.cohort?.id || (unmapped ? '' : 'No current cohort')}</p>
      </td>
      <td className="px-4 py-2.5 text-[11px] text-foreground-600">{row.learnerType ? LEARNER_TYPE_LABEL[row.learnerType] : '—'}</td>
      <td className="px-4 py-2.5">
        <Badge label={STATUS_LABEL[row.outcome]} tone={STATUS_TONE[row.outcome]} />
        {row.outcome === 'retry_scheduled' && row.nextAttemptAt && (
          <p className="mt-0.5 whitespace-nowrap text-[10px] text-foreground-400">Next try {dateTime(row.nextAttemptAt)}</p>
        )}
      </td>
      <td className="whitespace-nowrap px-4 py-2.5 text-[11px] text-foreground-500">{dateTime(row.sentAt)}</td>
      <td className="px-4 py-2.5 text-right text-[11px] tabular-nums text-foreground-600">{row.attemptCount}</td>
      <td className="px-4 py-2.5">
        <Badge label={OPEN_LABEL[row.openState]} tone={OPEN_TONE[row.openState]} />
        {row.openCount != null && <p className="mt-0.5 text-[10px] text-foreground-400">{count(row.openCount)} recorded</p>}
      </td>
      <td className="whitespace-nowrap px-4 py-2.5 text-[11px] text-foreground-500">
        {row.openCount == null ? '—' : (
          <>
            <p>{dateTime(row.firstOpenedAt)}</p>
            <p className="text-[10px] text-foreground-400">{dateTime(row.lastOpenedAt)}</p>
          </>
        )}
      </td>
      <td className="px-4 py-2.5 text-[11px]">
        {row.currentlyUnsubscribed
          ? <Badge label="Unsubscribed" tone="warn" />
          : <span className="text-foreground-400">No</span>}
      </td>
    </tr>
  );
}
