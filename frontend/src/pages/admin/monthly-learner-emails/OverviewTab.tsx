import { SourceNote } from '../_shared/AdminPage';
import type { CampaignMetrics, DeliveryOutcome, OverviewResponse } from '@/api/monthlyLearnerEmails';
import { Funnel, TrendChart, TrendTable } from './charts';
import {
  CAMPAIGN_STATUS, count, dateTime, monthLabel, percent, STATUS_LABEL, STATUS_TONE, TRACKING_LABEL, type Tone,
} from './labels';
import { Badge, MetricTile, PANEL_CLASS, SectionCard, UnavailableNote } from './ui';

// Every conditional section below depends on the data returned for the month
// (tracking records, number of campaign months), never on a campaign date.
// Missing tracking is hidden or labelled "Not tracked"; it is never shown as 0.

export function OverviewTab({ data }: { data: OverviewResponse }) {
  const metrics = data.metrics;
  const status = CAMPAIGN_STATUS[data.campaignStatus];
  if (!metrics) {
    return (
      <div className={`${PANEL_CLASS} p-10 text-center text-[13px] text-foreground-500`}>
        No monthly learner email campaign has been recorded yet.
      </div>
    );
  }
  const tracked = metrics.trackedSent != null;
  const showTrend = data.trends.length >= 2;

  return (
    <div className="space-y-4 md:space-y-5">
      {/* Campaign status */}
      <div className={`${PANEL_CLASS} flex flex-col gap-2 px-4 py-3 md:flex-row md:items-center md:justify-between`}>
        <div className="flex items-center gap-3">
          <Badge label={status.label} tone={status.tone} />
          <p className="text-[12px] text-foreground-600">
            <span className="font-semibold text-foreground-800">{monthLabel(data.month, 'long')} campaign.</span> {status.detail}
          </p>
        </div>
        <dl className="flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-foreground-500">
          <div><dt className="inline">Batch initialised: </dt><dd className="inline font-medium text-foreground-700">{dateTime(data.batchInitialisedAt)}</dd></div>
          <div><dt className="inline">Last accepted: </dt><dd className="inline font-medium text-foreground-700">{dateTime(metrics.lastSentAt)}</dd></div>
          <div><dt className="inline">Open tracking: </dt><dd className="inline font-medium text-foreground-700">{TRACKING_LABEL[metrics.trackingState]}</dd></div>
        </dl>
      </div>

      {/* Primary KPIs */}
      <div className="grid grid-cols-2 gap-3 md:gap-4 lg:grid-cols-4">
        <MetricTile label="Campaign recipients" value={count(metrics.recipients)} icon="ri-group-line"
          sub={`${count(metrics.mapped)} mapped learner IDs · ${count(metrics.unmapped)} unmapped`} />
        <MetricTile label="Accepted by Gmail" value={count(metrics.sent)} icon="ri-mail-send-line" tone="ok"
          sub="Accepted by the Gmail API, not confirmed inbox delivery" />
        <MetricTile label="Send success rate" value={percent(metrics.sendSuccessRate)} icon="ri-checkbox-circle-line"
          tone={metrics.sendSuccessRate != null && metrics.sendSuccessRate < 100 ? 'warn' : 'ok'}
          sub="Accepted ÷ (accepted + final failures + uncertain); scheduled retries excluded"
          unavailable={metrics.sendSuccessRate == null ? 'No outcomes yet' : undefined} />
        <MetricTile label="Recipients currently unsubscribed" value={count(metrics.recipientsCurrentlyUnsubscribed)}
          icon="ri-user-unfollow-line"
          sub={<>
            Of this month&rsquo;s filtered recipients.{' '}
            <span data-testid="global-unsubscribe-records">
              {count(data.currentUnsubscribes)} unsubscribe records in total (all months, unfiltered; records, not people).
            </span>
          </>} />
      </div>

      <OutcomeSummary metrics={metrics} />

      {/* Engagement: shown only when the month has tracking records. */}
      {!tracked && metrics.sent > 0 && (
        <UnavailableNote title={`Open tracking not available for ${monthLabel(data.month, 'long')}`}>
          No tracking record matches an accepted email in this month, so open metrics are not shown. They are unavailable, not zero.
        </UnavailableNote>
      )}
      {tracked && (
        <section aria-label="Email engagement" className="space-y-3">
          {metrics.trackingState === 'partial' && (
            <UnavailableNote title="Open tracking is partial for this month">
              {count(metrics.untrackedSent)} of {count(metrics.sent)} accepted emails have no tracking record. The open rate uses only the {count(metrics.trackedSent)} tracked emails.
            </UnavailableNote>
          )}
          <div className="grid grid-cols-2 gap-3 md:gap-4 lg:grid-cols-4">
            <MetricTile label="Tracked sent emails" value={count(metrics.trackedSent)} icon="ri-database-2-line" />
            <MetricTile label="Unique opened emails" value={count(metrics.uniqueOpened)} icon="ri-mail-open-line"
              sub="At least one recorded pixel request" />
            <MetricTile label="Unique open rate" value={percent(metrics.uniqueOpenRate)} icon="ri-pie-chart-2-line"
              sub="Unique opened ÷ tracked sent" />
            <MetricTile label="Total recorded opens" value={count(metrics.totalOpens)} icon="ri-eye-line"
              sub="Includes repeat and proxy loads" />
          </div>
        </section>
      )}

      {(showTrend || tracked) && (
        <div className={`grid gap-4 md:gap-5 ${showTrend && tracked ? 'xl:grid-cols-5' : ''}`}>
          {showTrend && (
            <div className={tracked ? 'xl:col-span-3' : ''}>
              <SectionCard
                title="Monthly campaign performance"
                description="Send success and unique open rate by campaign month. Months without tracking are gaps, not zero."
              >
                <TrendChart trends={data.trends} />
                <details className="mt-3">
                  <summary className="cursor-pointer text-[11px] font-semibold text-primary-700">View as table</summary>
                  <div className="mt-2"><TrendTable trends={data.trends} /></div>
                </details>
              </SectionCard>
            </div>
          )}
          {tracked && data.funnel && (
            <div className={showTrend ? 'xl:col-span-2' : ''}>
              <SectionCard
                title="Email engagement funnel"
                description="A recorded open is a tracking-pixel request, not proof the email was read."
              >
                <Funnel stages={data.funnel} />
              </SectionCard>
            </div>
          )}
        </div>
      )}

      <SectionCard
        title="Programme comparison"
        description={<>By each learner&rsquo;s <strong>current</strong> programme; the programme at the time of sending is not recorded.</>}
      >
        <ProgrammeTable data={data} />
      </SectionCard>

      <SourceNote>
        Read-only. n8n sends this email, records opens and manages unsubscribes; the LMS only reads its records.
      </SourceNote>
    </div>
  );
}

const OUTCOME_ORDER: DeliveryOutcome[] = ['sent', 'retry_scheduled', 'failed', 'uncertain', 'skipped', 'pending', 'processing'];

const OUTCOME_HINT: Partial<Record<DeliveryOutcome, string>> = {
  retry_scheduled: 'Failed attempt; n8n will try again',
  failed: 'No further attempt will be made',
  uncertain: 'Not retried automatically',
};

const BAR_TONE: Record<Tone, string> = {
  ok: 'bg-emerald-500',
  warn: 'bg-amber-400',
  bad: 'bg-red-500',
  neutral: 'bg-primary-300',
};

function outcomeValue(metrics: CampaignMetrics, outcome: DeliveryOutcome): number {
  return outcome === 'retry_scheduled' ? metrics.retryScheduled : metrics[outcome];
}

/** Every delivery outcome in one compact panel: a proportion bar plus the exact counts. */
function OutcomeSummary({ metrics }: { metrics: CampaignMetrics }) {
  const items = OUTCOME_ORDER.map(outcome => ({ outcome, value: outcomeValue(metrics, outcome) }));
  const total = Math.max(1, metrics.recipients);
  return (
    <section className={`${PANEL_CLASS} p-4`} aria-label="Delivery outcomes">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-heading text-sm font-semibold text-primary-800">Delivery outcomes</h2>
        <p className="text-[11px] text-foreground-500">
          <span className="font-semibold text-foreground-700" data-testid="outcome-retried">{count(metrics.retried)}</span> deliveries needed more than one attempt
        </p>
      </div>
      <div className="flex h-2.5 w-full gap-0.5 overflow-hidden rounded-full bg-background-100" aria-hidden="true">
        {items.filter(item => item.value > 0).map(item => (
          <span key={item.outcome} className={`h-full ${BAR_TONE[STATUS_TONE[item.outcome]]}`}
            style={{ width: `${(item.value / total) * 100}%` }} />
        ))}
      </div>
      <ul className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4 xl:grid-cols-7">
        {items.map(item => (
          <li key={item.outcome} data-testid={`outcome-${item.outcome}`} title={OUTCOME_HINT[item.outcome]}
            className={`flex min-w-0 items-start gap-2 ${item.value === 0 ? 'opacity-60' : ''}`}>
            <span className={`mt-1 h-2 w-2 shrink-0 rounded-full ${BAR_TONE[STATUS_TONE[item.outcome]]}`} aria-hidden="true" />
            <span className="min-w-0">
              <span className="block font-heading text-base font-semibold tabular-nums text-primary-800">{count(item.value)}</span>
              <span className="block text-[11px] leading-tight text-foreground-500">{STATUS_LABEL[item.outcome]}</span>
              {OUTCOME_HINT[item.outcome] && (
                <span className="block text-[10px] leading-tight text-foreground-400">{OUTCOME_HINT[item.outcome]}</span>
              )}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ProgrammeTable({ data }: { data: OverviewResponse }) {
  const rows = data.programmes;
  if (rows.length === 0) return <p className="text-[12px] text-foreground-500">No deliveries match these filters.</p>;
  const top = Math.max(1, ...rows.map(row => row.recipients));
  // Tracking columns appear only when at least one programme has tracking records.
  const anyTracked = rows.some(row => row.trackedSent != null);
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[12px]">
        <caption className="sr-only">Campaign performance by current programme</caption>
        <thead>
          <tr className="border-b border-foreground-400/50 text-[10px] uppercase tracking-wider text-foreground-400">
            <th scope="col" className="px-3 py-2 text-left font-medium">Current programme</th>
            <th scope="col" className="px-3 py-2 text-left font-medium">Recipients</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Accepted</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Send success</th>
            {anyTracked && (
              <>
                <th scope="col" className="px-3 py-2 text-right font-medium">Tracked</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">Unique opened</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">Open rate</th>
              </>
            )}
          </tr>
        </thead>
        <tbody>
          {rows.map(row => {
            const untracked = row.trackedSent == null;
            return (
              <tr key={row.key} className="border-b border-background-100/50 hover:bg-primary-50/40">
                <th scope="row" className={`px-3 py-2 text-left font-medium ${row.key.startsWith('__') ? 'italic text-foreground-500' : 'text-foreground-800'}`}>{row.name}</th>
                <td className="px-3 py-2">
                  <div className="flex items-center gap-2">
                    <span className="w-10 text-right tabular-nums">{count(row.recipients)}</span>
                    <span className="hidden h-2 w-28 rounded-full bg-background-100 sm:block" aria-hidden="true">
                      <span className="block h-2 rounded-full bg-primary-500" style={{ width: `${(row.recipients / top) * 100}%` }} />
                    </span>
                  </div>
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{count(row.sent)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{percent(row.sendSuccessRate)}</td>
                {anyTracked && (
                  <>
                    <td className="px-3 py-2 text-right tabular-nums">{untracked ? <span className="text-amber-700">Not tracked</span> : count(row.trackedSent)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{untracked ? '—' : count(row.uniqueOpened)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{untracked ? '—' : percent(row.uniqueOpenRate)}</td>
                  </>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
