import type { ReactNode } from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { DeliveryRow, OverviewResponse, UnsubscribesResponse } from '@/api/monthlyLearnerEmails';
import { ThemeProvider, THEME_STORAGE_KEY } from '@/hooks/useTheme';
import { adminNavItems } from '@/mocks/navigation';

const fetchOverview = vi.fn();
const fetchDeliveries = vi.fn();
const fetchUnsubscribes = vi.fn();
const exportDeliveries = vi.fn();
const exportUnsubscribes = vi.fn();
vi.mock('@/api/monthlyLearnerEmails', () => ({
  fetchMonthlyEmailOverview: (...args: unknown[]) => fetchOverview(...args),
  fetchMonthlyEmailDeliveries: (...args: unknown[]) => fetchDeliveries(...args),
  fetchMonthlyEmailUnsubscribes: (...args: unknown[]) => fetchUnsubscribes(...args),
  exportMonthlyEmailDeliveries: (...args: unknown[]) => exportDeliveries(...args),
  exportMonthlyEmailUnsubscribes: (...args: unknown[]) => exportUnsubscribes(...args),
}));
vi.mock('@/hooks/useToast', () => ({ useToast: () => ({ success: vi.fn(), error: vi.fn() }) }));
vi.mock('../_shared/AdminPage', async importOriginal => {
  const actual = await importOriginal<typeof import('../_shared/AdminPage')>();
  return {
    ...actual,
    AdminPage: ({ heroTitle, stats, actions, children }: {
      heroTitle: string; stats?: { label: string; value: ReactNode }[]; actions?: ReactNode; children: ReactNode;
    }) => (
      <main>
        <h1>{heroTitle}</h1>
        <dl>{stats?.map(stat => <div key={stat.label} data-testid={`hero-${stat.label}`}><dt>{stat.label}</dt><dd>{stat.value}</dd></div>)}</dl>
        {actions}
        {children}
      </main>
    ),
  };
});

const Page = (await import('./page')).default;

function december(overrides: Partial<OverviewResponse> = {}): OverviewResponse {
  return {
    months: ['2026-12'],
    month: '2026-12',
    campaignStatus: 'completed',
    batchInitialisedAt: '2026-12-02T09:57:45Z',
    metrics: {
      recipients: 430, sent: 430, failed: 0, retryScheduled: 0, uncertain: 0, skipped: 0, pending: 0, processing: 0,
      mapped: 429, unmapped: 1, retried: 0, sendSuccessRate: 100, trackingState: 'not_tracked',
      trackedSent: null, untrackedSent: null, uniqueOpened: null, uniqueOpenRate: null, totalOpens: null,
      recipientsCurrentlyUnsubscribed: 1, lastSentAt: '2026-12-02T12:16:12Z', lastOpenedAt: null,
    },
    currentUnsubscribes: 1,
    trends: [{ month: '2026-12', recipients: 430, sent: 430, failed: 0, retryScheduled: 0, uncertain: 0, sendSuccessRate: 100, trackingState: 'not_tracked', trackedSent: null, uniqueOpened: null, uniqueOpenRate: null }],
    funnel: [
      { key: 'recipients', label: 'Campaign recipients', value: 430 },
      { key: 'accepted', label: 'Accepted by Gmail', value: 430 },
      { key: 'tracked', label: 'Tracked sent emails', value: null },
      { key: 'opened', label: 'Opened (≥1 recorded open)', value: null },
    ],
    programmes: [
      { key: 'P1', name: 'Programme One', recipients: 429, sent: 429, sendSuccessRate: 100, trackedSent: null, uniqueOpened: null, uniqueOpenRate: null },
      { key: '__unmapped__', name: 'Unmapped historical delivery', recipients: 1, sent: 1, sendSuccessRate: 100, trackedSent: null, uniqueOpened: null, uniqueOpenRate: null },
    ],
    filterOptions: {
      programmes: [{ id: 'P1', name: 'Programme One' }], cohorts: [{ id: 'C1', name: 'Cohort One' }],
      learnerTypes: ['apprenticeship', 'commercial', 'unknown'],
      statuses: ['sent', 'retry_scheduled', 'failed', 'uncertain', 'skipped', 'pending', 'processing'],
      identitySources: ['learners', 'legacy_mapped', 'legacy_unmapped'],
    },
    dataUpdatedAt: '2026-12-02T13:10:49Z',
    generatedAt: '2026-12-05T10:00:00Z',
    ...overrides,
  };
}

function trackedJanuary(trackingState: 'tracked' | 'partial' = 'partial'): OverviewResponse {
  const base = december();
  return december({
    months: ['2027-01', '2026-12'], month: '2027-01',
    metrics: { ...base.metrics!, trackingState, trackedSent: 400, untrackedSent: trackingState === 'partial' ? 30 : 0, uniqueOpened: 100, uniqueOpenRate: 25, totalOpens: 180 },
    trends: [
      base.trends[0],
      { month: '2027-01', recipients: 430, sent: 430, failed: 0, retryScheduled: 0, uncertain: 0, sendSuccessRate: 100, trackingState, trackedSent: 400, uniqueOpened: 100, uniqueOpenRate: 25 },
    ],
    funnel: [
      { key: 'recipients', label: 'Campaign recipients', value: 430 },
      { key: 'accepted', label: 'Accepted by Gmail', value: 430 },
      { key: 'tracked', label: 'Tracked sent emails', value: 400 },
      { key: 'opened', label: 'Opened (≥1 recorded open)', value: 100 },
    ],
    programmes: [
      { key: 'P1', name: 'Programme One', recipients: 429, sent: 429, sendSuccessRate: 100, trackedSent: 400, uniqueOpened: 100, uniqueOpenRate: 25 },
      { key: '__unmapped__', name: 'Unmapped historical delivery', recipients: 1, sent: 1, sendSuccessRate: 100, trackedSent: null, uniqueOpened: null, uniqueOpenRate: null },
    ],
  });
}

const unmappedDelivery: DeliveryRow = {
  deliveryId: 7, campaignMonth: '2026-12', learnerId: null, learnerName: null, identitySource: 'legacy_unmapped',
  recipientEmail: 'historic@example.invalid', programme: null, cohort: null, learnerType: null, status: 'sent',
  outcome: 'sent', nextAttemptAt: null, sentAt: '2026-12-02T12:00:00Z', attemptCount: 1, openState: 'not_tracked', firstOpenedAt: null,
  lastOpenedAt: null, openCount: null, currentlyUnsubscribed: false,
};
const mappedDelivery: DeliveryRow = {
  ...unmappedDelivery, deliveryId: 8, learnerId: 101, learnerName: 'Learner A', identitySource: 'legacy_mapped',
  recipientEmail: 'learner-a@example.invalid', programme: { id: 'P1', name: 'Programme One' },
  cohort: { id: 'C1', name: 'Cohort One' }, learnerType: 'commercial', currentlyUnsubscribed: true,
};

function renderAt(path = '/admin/monthly-learner-emails') {
  return render(<ThemeProvider><MemoryRouter initialEntries={[path]}><Page /></MemoryRouter></ThemeProvider>);
}

beforeEach(() => {
  window.localStorage.removeItem(THEME_STORAGE_KEY);
  for (const mock of [fetchOverview, fetchDeliveries, fetchUnsubscribes, exportDeliveries, exportUnsubscribes]) mock.mockReset();
  fetchOverview.mockResolvedValue(december());
  fetchDeliveries.mockResolvedValue({ count: 2, page: 1, pageSize: 25, results: [mappedDelivery, unmappedDelivery], generatedAt: '' });
  exportDeliveries.mockResolvedValue(undefined);
  exportUnsubscribes.mockResolvedValue(undefined);
});

describe('Monthly Learner Emails — navigation', () => {
  it('sits directly below Email Delivery in the Platform group', () => {
    const platform = adminNavItems.find(item => item.id === 'admin-group-platform')!;
    const ids = platform.children!.map(item => item.id);
    expect(ids[ids.indexOf('admin-notifications') + 1]).toBe('admin-monthly-learner-emails');
    expect(platform.children!.find(item => item.id === 'admin-monthly-learner-emails')).toMatchObject({
      label: 'Monthly Learner Emails', href: '/admin/monthly-learner-emails',
    });
  });
});

describe('Monthly Learner Emails — overview', () => {
  it('shows December 2026 as 430 accepted, 429 mapped, 1 unmapped, with opens not tracked (never zero)', async () => {
    renderAt();
    await screen.findByText('December 2026 campaign.');
    // The header carries no duplicate KPI figures.
    expect(screen.queryAllByTestId(/^hero-/)).toHaveLength(0);
    expect(within(screen.getByTestId('metric-Accepted by Gmail')).getByText('430')).toBeInTheDocument();
    // Business wording: no learner-ID mapping breakdown, no internal system names.
    expect(screen.getByTestId('metric-Campaign recipients').textContent).not.toMatch(/mapped/i);
    expect(screen.getByTestId('metric-Accepted by Gmail').textContent).toMatch(/not confirmed inbox delivery/);
    expect(document.body.textContent).not.toMatch(/n8n|canonical|legacy|automation/i);
    expect(screen.queryByText(/the LMS only reads/)).not.toBeInTheDocument();
    expect(within(screen.getByTestId('metric-Send success rate')).getByText('100.0%')).toBeInTheDocument();
    expect(within(screen.getByTestId('metric-Recipients currently unsubscribed')).getByText('1')).toBeInTheDocument();
    // One concise note replaces the tracking cards, funnel and open columns; nothing reads as zero opens.
    expect(screen.getByText('Open tracking not available for December 2026')).toBeInTheDocument();
    for (const label of ['Tracked sent emails', 'Unique opened emails', 'Unique open rate', 'Total recorded opens']) {
      expect(screen.queryByTestId(`metric-${label}`)).not.toBeInTheDocument();
    }
    expect(screen.queryByRole('list', { name: 'Email engagement funnel' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Open rate' })).not.toBeInTheDocument();
    // One campaign month: no trend chart.
    expect(screen.queryByRole('region', { name: 'Monthly campaign performance' })).not.toBeInTheDocument();
    // Every programme row stays.
    expect(screen.getByRole('rowheader', { name: 'Programme One' })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'No matching learner (historical)' })).toBeInTheDocument();
    // Genuine zeros remain visible in the outcome summary.
    expect(within(screen.getByTestId('outcome-sent')).getByText('430')).toBeInTheDocument();
    for (const outcome of ['retry_scheduled', 'failed', 'uncertain', 'skipped', 'pending', 'processing']) {
      expect(within(screen.getByTestId(`outcome-${outcome}`)).getByText('0')).toBeInTheDocument();
    }
    expect(fetchOverview).toHaveBeenCalledWith(expect.objectContaining({ month: '' }));
  });

  it('shows engagement, funnel, trend and open columns automatically once tracking exists (partial included)', async () => {
    fetchOverview.mockResolvedValue(trackedJanuary('partial'));
    renderAt('/admin/monthly-learner-emails?month=2027-01');
    await screen.findByText('January 2027 campaign.');
    expect(within(screen.getByTestId('metric-Unique open rate')).getByText('25.0%')).toBeInTheDocument();
    expect(within(screen.getByTestId('metric-Total recorded opens')).getByText('180')).toBeInTheDocument();
    expect(screen.getByText(/Opens were not tracked for 30 of 430 accepted emails/)).toBeInTheDocument();
    expect(screen.queryByText(/Open tracking not available/)).not.toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Email engagement funnel' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Monthly campaign performance' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Open rate' })).toBeInTheDocument();
    const unmapped = screen.getByRole('rowheader', { name: 'No matching learner (historical)' }).closest('tr')!;
    expect(within(unmapped).getByText('Not tracked')).toBeInTheDocument();
    expect(fetchOverview).toHaveBeenCalledWith(expect.objectContaining({ month: '2027-01' }));
  });

  it('refreshes by re-reading the data only', async () => {
    renderAt();
    await screen.findByText('December 2026 campaign.');
    const before = fetchOverview.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: /Refresh data/ }));
    await waitFor(() => expect(fetchOverview.mock.calls.length).toBeGreaterThan(before));
    expect(exportDeliveries).not.toHaveBeenCalled();
  });

  it('explains missing tracking from the records, not from the campaign date', async () => {
    fetchOverview.mockResolvedValue(december({ months: ['2027-02', '2026-12'], month: '2027-02' }));
    renderAt('/admin/monthly-learner-emails?month=2027-02');
    await screen.findByText('February 2027 campaign.');
    const note = screen.getByText('Open tracking not available for February 2027').parentElement!;
    expect(note.textContent).toMatch(/Opens were not tracked for this month/);
    expect(note.textContent).toMatch(/unavailable, not zero/);
    expect(note.textContent).not.toMatch(/January 2027|started with/);
  });

  it('keeps final failures, scheduled retries and uncertain outcomes apart', async () => {
    fetchOverview.mockResolvedValue(december({
      campaignStatus: 'in_progress',
      metrics: { ...december().metrics!, sent: 425, failed: 2, retryScheduled: 2, uncertain: 1, sendSuccessRate: 99.3 },
    }));
    renderAt();
    await screen.findByText('December 2026 campaign.');
    const outcomes = screen.getByRole('region', { name: 'Delivery outcomes' });
    expect(within(within(outcomes).getByTestId('outcome-failed')).getByText('2')).toBeInTheDocument();
    expect(within(outcomes).getByTestId('outcome-failed').textContent).toMatch(/Failed \(final\)/);
    expect(within(within(outcomes).getByTestId('outcome-retry_scheduled')).getByText('2')).toBeInTheDocument();
    expect(within(outcomes).getByTestId('outcome-retry_scheduled').textContent).toMatch(/retry scheduled/);
    expect(within(within(outcomes).getByTestId('outcome-uncertain')).getByText('1')).toBeInTheDocument();
    expect(within(outcomes).getByTestId('outcome-sent').textContent).toMatch(/425/);
    // The calculation sits in a tooltip on the Send success rate card.
    const info = within(screen.getByTestId('metric-Send success rate')).getByRole('button', { name: 'How send success rate is calculated' });
    const tooltip = screen.getByRole('tooltip');
    expect(info).toHaveAttribute('aria-describedby', tooltip.id);
    expect(tooltip.textContent).toBe('Accepted ÷ (accepted + final failures + uncertain). Emails waiting for a scheduled retry are not counted yet.');
    expect(screen.getByText(/due to be retried/)).toBeInTheDocument();
  });

  it('labels the global unsubscribe record count apart from this month\'s filtered recipients', async () => {
    fetchOverview.mockResolvedValue(december({ currentUnsubscribes: 12 }));
    renderAt();
    await screen.findByText('December 2026 campaign.');
    const scoped = screen.getByTestId('metric-Recipients currently unsubscribed');
    expect(within(scoped).getByText('1')).toBeInTheDocument();
    expect(scoped.textContent).toMatch(/Of this month.s recipients matching the filters/);
    expect(screen.getByTestId('global-unsubscribe-records').textContent)
      .toBe('12 unsubscribes in total across all months, unaffected by filters.');
  });

  it('keeps a requested month without campaign data selected and labelled', async () => {
    const empty = {
      ...december().metrics!, recipients: 0, sent: 0, mapped: 0, unmapped: 0, sendSuccessRate: null,
      trackingState: 'no_sent' as const, recipientsCurrentlyUnsubscribed: 0, lastSentAt: null,
    };
    fetchOverview.mockResolvedValue(december({ month: '2027-05', campaignStatus: 'no_data', metrics: empty }));
    renderAt('/admin/monthly-learner-emails?month=2027-05');
    const select = await screen.findByLabelText('Campaign month') as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('2027-05'));
    expect(within(select).getByRole('option', { name: 'May 2027 (no campaign data)' })).toBeInTheDocument();
    expect(within(select).getByRole('option', { name: 'December 2026' })).toBeInTheDocument();
    expect(Array.from(select.options).map(option => option.value)).toEqual(['2027-05', '2026-12']);
    expect(screen.getByText('May 2027 campaign.')).toBeInTheDocument();
    expect(screen.getByText('No campaign data')).toBeInTheDocument();
  });

  it('draws chart marks in the dark-theme series colour when dark mode is on', async () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, 'dark');
    fetchOverview.mockResolvedValue(trackedJanuary('tracked'));
    renderAt('/admin/monthly-learner-emails?month=2027-01');
    const funnel = await screen.findByRole('list', { name: 'Email engagement funnel' });
    const bars = Array.from(funnel.querySelectorAll<HTMLElement>('div[style]'));
    expect(bars.length).toBeGreaterThan(0);
    expect(bars.every(bar => bar.style.backgroundColor === 'rgb(139, 92, 246)')).toBe(true);
  });

  it('passes current-record segment filters to the API', async () => {
    renderAt();
    await screen.findByText('December 2026 campaign.');
    fireEvent.change(screen.getByLabelText('Learner type (current)'), { target: { value: 'commercial' } });
    await waitFor(() => expect(fetchOverview).toHaveBeenLastCalledWith(expect.objectContaining({ learnerType: 'commercial' })));
    const match = screen.getByLabelText('Learner match');
    expect(within(match).getByRole('option', { name: 'Earlier record, no learner match' })).toHaveValue('legacy_unmapped');
    fireEvent.change(match, { target: { value: 'legacy_unmapped' } });
    await waitFor(() => expect(fetchOverview).toHaveBeenLastCalledWith(expect.objectContaining({ identitySource: 'legacy_unmapped' })));
  });
});

describe('Monthly Learner Emails — deliveries', () => {
  it('lists the unmapped historical delivery without inventing an identity', async () => {
    renderAt('/admin/monthly-learner-emails?tab=deliveries');
    expect(await screen.findByText('No matching learner')).toBeInTheDocument();
    expect(screen.getByText('Earlier record, no learner match', { selector: 'p' })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/n8n|canonical|legacy/i);
    expect(screen.getByText('historic@example.invalid')).toBeInTheDocument();
    expect(screen.getByText('ID 101 · Earlier record, matched to learner')).toBeInTheDocument();
    expect(screen.getAllByText('Accepted by Gmail').length).toBeGreaterThan(0);
    const table = screen.getByRole('table', { name: 'Monthly learner email deliveries' });
    expect(within(table).getAllByText('Not tracked')).toHaveLength(2);
    expect(within(table).getByText('Unsubscribed')).toBeInTheDocument();
    expect(fetchDeliveries).toHaveBeenCalledWith(expect.objectContaining({ month: '2026-12', page: 1, sort: 'sentAt', dir: 'desc' }));
  });

  it('shows a scheduled retry with its next attempt, apart from a final failure', async () => {
    fetchDeliveries.mockResolvedValue({ count: 2, page: 1, pageSize: 25, generatedAt: '', results: [
      { ...mappedDelivery, deliveryId: 20, status: 'failed', outcome: 'retry_scheduled', nextAttemptAt: '2026-12-02T12:15:00Z', sentAt: null, openState: 'not_applicable', currentlyUnsubscribed: false },
      { ...mappedDelivery, deliveryId: 21, status: 'failed', outcome: 'failed', nextAttemptAt: null, attemptCount: 3, sentAt: null, openState: 'not_applicable', currentlyUnsubscribed: false },
    ] });
    renderAt('/admin/monthly-learner-emails?tab=deliveries');
    const table = await screen.findByRole('table', { name: 'Monthly learner email deliveries' });
    await within(table).findByText('Failed - retry scheduled');
    expect(within(table).getByText('Failed (final)')).toBeInTheDocument();
    expect(within(table).getAllByText(/^Next try /)).toHaveLength(1);
    expect(screen.getByText(/shows whether this recipient has opted out of the monthly email today/)).toBeInTheDocument();
    expect(screen.getByText(/learner.s current address, which may differ/)).toBeInTheDocument();
    const outcome = screen.getByLabelText('Delivery outcome');
    expect(within(outcome).getByRole('option', { name: 'Failed - retry scheduled' })).toHaveValue('retry_scheduled');
  });

  it('filters, sorts and returns to page one on change', async () => {
    renderAt('/admin/monthly-learner-emails?tab=deliveries');
    await screen.findByText('No matching learner');
    fireEvent.change(screen.getByLabelText('Opens'), { target: { value: 'not_tracked' } });
    await waitFor(() => expect(fetchDeliveries).toHaveBeenLastCalledWith(expect.objectContaining({ opened: 'not_tracked', page: 1 })));
    fireEvent.click(screen.getByRole('button', { name: /Attempts/ }));
    await waitFor(() => expect(fetchDeliveries).toHaveBeenLastCalledWith(expect.objectContaining({ sort: 'attempts', dir: 'desc' })));
    expect(screen.getByRole('columnheader', { name: /Attempts/ })).toHaveAttribute('aria-sort', 'descending');
  });

  it('exports the complete filtered set through the server', async () => {
    renderAt('/admin/monthly-learner-emails?tab=deliveries&identitySource=legacy_unmapped');
    await screen.findByText('No matching learner');
    fireEvent.change(screen.getByLabelText('Delivery outcome'), { target: { value: 'sent' } });
    await waitFor(() => expect(fetchDeliveries).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'sent' })));
    fireEvent.click(screen.getByRole('button', { name: /Export CSV/ }));
    await waitFor(() => expect(exportDeliveries).toHaveBeenCalledTimes(1));
    expect(exportDeliveries).toHaveBeenCalledWith(expect.objectContaining({
      month: '2026-12', status: 'sent', identitySource: 'legacy_unmapped',
    }));
  });
});

describe('Monthly Learner Emails — unsubscribes', () => {
  const unsubscribes: UnsubscribesResponse = {
    count: 2, page: 1, pageSize: 25, totalCurrent: 2, unmappedCurrent: 1, generatedAt: '',
    trend: [{ month: '2026-12', count: 2 }],
    results: [
      { learnerId: 101, learnerName: 'Learner A', identitySource: 'legacy_mapped', email: 'learner-a@example.invalid', unsubscribedAt: '2026-12-02T13:00:00Z', programme: { id: 'P1', name: 'Programme One' }, cohort: null, learnerType: 'commercial' },
      { learnerId: null, learnerName: null, identitySource: 'legacy_unmapped', email: 'old@example.invalid', unsubscribedAt: '2026-12-02T14:00:00Z', programme: null, cohort: null, learnerType: null },
    ],
  };

  it('is informational: current preferences, no change actions, no campaign month', async () => {
    fetchUnsubscribes.mockResolvedValue(unsubscribes);
    renderAt('/admin/monthly-learner-emails?tab=unsubscribes');
    const table = await screen.findByRole('table', { name: 'Current monthly learner email unsubscribe preferences' });
    expect(await within(table).findByText('No matching learner')).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/n8n|canonical|legacy|retained/i);
    expect(screen.queryByText(/Managed by/)).not.toBeInTheDocument();
    // One month of records: a sentence, not a chart.
    expect(screen.getByText('All 2 matching unsubscribes were made in December 2026.')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Unsubscribes by month' })).not.toBeInTheDocument();
    expect(within(screen.getByTestId('metric-Current unsubscribes (all)')).getByText('2')).toBeInTheDocument();
    expect(screen.queryByLabelText('Campaign month')).not.toBeInTheDocument();
    // Outside the column headers (sorting only), the tab offers nothing but export and paging.
    const panel = screen.getByRole('tabpanel');
    const actions = within(panel).getAllByRole('button')
      .filter(button => !button.closest('thead'))
      .map(button => button.textContent?.trim() ?? '');
    expect(actions.length).toBeGreaterThan(0);
    expect(actions.every(text => ['Export CSV', 'Previous', 'Next'].includes(text))).toBe(true);
    const query = fetchUnsubscribes.mock.calls[0][0];
    expect(query.month).toBe('');
    fireEvent.click(screen.getByRole('button', { name: /Export CSV/ }));
    await waitFor(() => expect(exportUnsubscribes).toHaveBeenCalledTimes(1));
  });

  it('charts unsubscribes by month only when records span two or more months', async () => {
    fetchUnsubscribes.mockResolvedValue({ ...unsubscribes, trend: [{ month: '2026-12', count: 1 }, { month: '2027-01', count: 1 }] });
    renderAt('/admin/monthly-learner-emails?tab=unsubscribes');
    expect(await screen.findByRole('region', { name: 'Unsubscribes by month' })).toBeInTheDocument();
    expect(screen.queryByText(/matching unsubscribes were made in/)).not.toBeInTheDocument();
  });
});
