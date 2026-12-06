// ============================================================================
// Monthly Learner Emails — automation.monthly_learner_email_* (read-only)
//
// Reporting for the monthly learner resources email that n8n sends. n8n owns
// sending, open tracking and unsubscribe preferences; this page only reads
// them through /login_api/admin/monthly-learner-emails/* (Super Admin only).
// It is independent of the Email Delivery page, which reports the LMS's own
// invitation and password-reset mail.
//
// Unavailable history is shown as unavailable, never as zero: a month with no
// tracking records has its opens shown as "Not tracked".
// ============================================================================
import { useCallback, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { AppIcon } from '@/components/feature/AppIcon';
import { AdminPage, DataPanel } from '../_shared/AdminPage';
import { useAdminData } from '../_shared/useAdminData';
import { fetchMonthlyEmailOverview, type SegmentQuery } from '@/api/monthlyLearnerEmails';
import { DeliveriesTab } from './DeliveriesTab';
import { OverviewTab } from './OverviewTab';
import { UnsubscribesTab } from './UnsubscribesTab';
import { dateTime, IDENTITY_LABEL, LEARNER_TYPE_LABEL, monthLabel } from './labels';
import { BUTTON_CLASS, FilterSelect, PANEL_CLASS } from './ui';

const TABS = [
  { id: 'overview', label: 'Overview', icon: 'ri-dashboard-line' },
  { id: 'deliveries', label: 'Deliveries', icon: 'ri-mail-send-line' },
  { id: 'unsubscribes', label: 'Unsubscribes', icon: 'ri-user-unfollow-line' },
] as const;
type TabId = typeof TABS[number]['id'];

const SEGMENT_KEYS = ['programme', 'cohort', 'learnerType', 'identitySource'] as const;

export default function MonthlyLearnerEmailsPage() {
  const [params, setParams] = useSearchParams();
  const tab: TabId = (TABS.find(item => item.id === params.get('tab'))?.id) ?? 'overview';
  const requestedMonth = params.get('month') || '';
  const segmentFilters: SegmentQuery = Object.fromEntries(
    SEGMENT_KEYS.map(key => [key, params.get(key) || '']),
  );
  const [refreshKey, setRefreshKey] = useState(0);

  const overviewKey = JSON.stringify({ month: requestedMonth, ...segmentFilters });
  const { data, loading, error, reload } = useAdminData(
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useCallback(() => fetchMonthlyEmailOverview({ month: requestedMonth, ...segmentFilters }), [overviewKey]),
    [overviewKey, refreshKey],
  );

  // The month the overview resolved to (latest campaign when none was chosen),
  // so every tab describes the same month the selector shows.
  const month = requestedMonth || data?.month || '';
  const segment: SegmentQuery = { month, ...segmentFilters };

  const update = (changes: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value); else next.delete(key);
    }
    setParams(next, { replace: true });
  };

  // A month requested in the URL that has no campaign records (so is absent
  // from `months`) stays selectable and labelled, so the selector always shows
  // the month every tab is describing.
  const knownMonths = data?.months ?? [];
  const monthOptions = month && !knownMonths.includes(month)
    ? [...knownMonths, month].sort().reverse()
    : knownMonths;

  const anySegment = SEGMENT_KEYS.some(key => params.get(key));
  const options = data?.filterOptions;

  return (
    <AdminPage
      title="Monthly Learner Emails"
      subtitle="Delivery, open tracking and unsubscribes for the monthly learner email"
      icon="ri-line-chart-line"
      heroTitle="Monthly learner email analytics"
      heroBlurb="Read-only reporting on the monthly learner resources email sent by n8n."
      actions={(
        <button
          type="button"
          onClick={() => { setRefreshKey(key => key + 1); reload(); }}
          disabled={loading}
          className={BUTTON_CLASS}
          title="Re-read the latest records. This does not run or trigger any automation."
        >
          <AppIcon className={loading ? 'ri-loader-4-line animate-spin' : 'ri-refresh-line'} aria-hidden="true"></AppIcon>
          Refresh data
        </button>
      )}
    >
      {/* Shared filters — one row, above every chart and table. */}
      <div className={`${PANEL_CLASS} flex flex-col gap-3 p-3 md:p-4`}>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-6 xl:items-end">
          {tab !== 'unsubscribes' && (
            <FilterSelect label="Campaign month" value={month} onChange={value => update({ month: value })}>
              {monthOptions.map(value => (
                <option key={value} value={value}>
                  {monthLabel(value, 'long')}{data && !knownMonths.includes(value) ? ' (no campaign data)' : ''}
                </option>
              ))}
              {!monthOptions.length && <option value="">No campaigns yet</option>}
            </FilterSelect>
          )}
          <FilterSelect label="Programme (current)" value={params.get('programme') || ''} onChange={value => update({ programme: value })}>
            <option value="">All programmes</option>
            {options?.programmes.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            <option value="__none__">No current programme</option>
          </FilterSelect>
          <FilterSelect label="Cohort (current)" value={params.get('cohort') || ''} onChange={value => update({ cohort: value })}>
            <option value="">All cohorts</option>
            {options?.cohorts.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            <option value="__none__">No current cohort</option>
          </FilterSelect>
          <FilterSelect label="Learner type (current)" value={params.get('learnerType') || ''} onChange={value => update({ learnerType: value })}>
            <option value="">All types</option>
            {(options?.learnerTypes ?? []).map(value => <option key={value} value={value}>{LEARNER_TYPE_LABEL[value]}</option>)}
          </FilterSelect>
          <FilterSelect label="Identity source" value={params.get('identitySource') || ''} onChange={value => update({ identitySource: value })}>
            <option value="">All identities</option>
            {(options?.identitySources ?? []).map(value => <option key={value} value={value}>{IDENTITY_LABEL[value]}</option>)}
          </FilterSelect>
          {anySegment && (
            <button
              type="button"
              onClick={() => update(Object.fromEntries(SEGMENT_KEYS.map(key => [key, ''])))}
              className="cursor-pointer self-end rounded-xl px-3 py-2 text-xs font-semibold text-foreground-500 hover:text-primary-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500"
            >
              Clear filters
            </button>
          )}
        </div>
        <p className="text-[11px] text-foreground-400">
          Programme, cohort and type are the learner&rsquo;s <strong>current</strong> values.
          {data && <> · Latest recorded activity: <span className="font-medium text-foreground-600">{dateTime(data.dataUpdatedAt)}</span> · Loaded: <span className="font-medium text-foreground-600">{dateTime(data.generatedAt)}</span></>}
        </p>
      </div>

      <div className="flex gap-1 overflow-x-auto rounded-xl bg-background-100 p-1" role="tablist" aria-label="Monthly learner email views">
        {TABS.map(item => (
          <button
            key={item.id}
            id={`mle-tab-${item.id}`}
            type="button"
            role="tab"
            aria-selected={tab === item.id}
            aria-controls={`mle-panel-${item.id}`}
            onClick={() => update({ tab: item.id === 'overview' ? '' : item.id })}
            className={`inline-flex cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg px-4 py-2 text-xs font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 ${tab === item.id ? 'bg-white text-primary-700 shadow-sm' : 'text-foreground-500 hover:text-foreground-800'}`}
          >
            <AppIcon className={item.icon} aria-hidden="true"></AppIcon>
            {item.label}
          </button>
        ))}
      </div>

      <div role="tabpanel" id={`mle-panel-${tab}`} aria-labelledby={`mle-tab-${tab}`}>
        <DataPanel loading={loading && !data} error={error} onRetry={reload}>
          {data && tab === 'overview' && <OverviewTab data={data} />}
          {data && tab === 'deliveries' && <DeliveriesTab segment={segment} refreshKey={refreshKey} />}
          {data && tab === 'unsubscribes' && <UnsubscribesTab segment={segment} refreshKey={refreshKey} />}
        </DataPanel>
      </div>
    </AdminPage>
  );
}
