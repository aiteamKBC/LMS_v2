import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readLearnerJson } from '@/api/learnerRead';
import { QualityHubShell } from '../QualityHubShell';
import { forms, monthly, percent, selection, subset } from './impactData';

vi.mock('@/api/learnerRead', () => ({ readLearnerJson: vi.fn(), LEARNER_SOURCE_READ_TIMEOUT_MS: 180000 }));
vi.mock('@/lib/personalLearning', () => ({ learningFetch: vi.fn().mockRejectedValue(new Error('unavailable')) }));
const row = { date: '2026-01-12', group: 'B', total: 2, base: 2, positive: 0 };
const feedback = { asOf: '2026-01-20T08:00:00Z', buckets: [row, { ...row, group: 'A', positive: 1 }] };
function open(query: string) {
  render(<MemoryRouter initialEntries={['/?' + query]}>
    <QualityHubShell preview={false} userName="Private user" capabilities={{
      modes: ['manager', 'executive', 'team'], canAllocate: false, canReview: false, canRequestAnalysis: false,
    }}>{loc => <p>Internal {loc.mode} {loc.page}</p>}</QualityHubShell>
  </MemoryRouter>);
}
beforeEach(() => {
  vi.mocked(readLearnerJson).mockReset().mockImplementation(async url => {
    if (url.includes('/feedback/')) return feedback;
    throw new Error('unavailable');
  });
});

describe('Quality and impact', () => {
  it('keeps the executive controls outside the presentation and restores navigation and dates', async () => {
    open('mode=executive&focus=highlights&page=feedback&period=all');
    const modes = within(screen.getByRole('navigation', { name: 'Quality workspace' }));
    expect(modes.getByRole('link', { name: 'Executive' })).toHaveAttribute('aria-current', 'page');
    expect(modes.getByRole('link', { name: 'Quality Manager' })).toHaveAttribute('href', '/?mode=manager');
    expect(modes.getByRole('link', { name: 'Quality Team' })).toHaveAttribute('href', '/?mode=team');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Quality & Impact');
    fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }));
    fireEvent.click(screen.getByRole('button', { name: 'Present' }));
    expect(screen.queryByRole('complementary')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Account' })).toBeNull();
    expect(screen.queryByRole('navigation', { name: 'Quality workspace' })).toBeNull();
    expect(await screen.findByRole('combobox', { name: 'Form type' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Exit presentation' }));
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByLabelText('Reporting period')).toHaveValue('all');
    expect(screen.getByRole('navigation', { name: 'Evidence Centre' })).toBeVisible();
  });

  it('opens read-only team reports from the private account menu without carrying presentation filters', async () => {
    open('mode=executive&focus=highlights&page=feedback&period=all');
    fireEvent.click(screen.getByRole('button', { name: 'Account' }));
    const link = screen.getByRole('link', { name: /Quality Team · Read-only/ });
    expect(link.getAttribute('href')).not.toContain('focus=');
    fireEvent.click(link);
    expect(await screen.findByText('Internal team iqa')).toBeVisible();
  });
  it('distinguishes a real zero from absent data, and preserves missing months', () => {
    expect(percent(0, 2)).toBe('0.0%');
    expect(percent(0, 0)).toBe('Insufficient evidence');
    expect(monthly([row, { ...row, date: '2026-03-01', positive: 1 }]).map(p => p.value)).toEqual([0,null,50]);
    expect(forms(feedback.buckets).map(f => f.group)).toEqual(['A','B']);
  });
  it('respects explicit all-time dates and different review windows', () => {
    const clock = vi.useFakeTimers().setSystemTime(new Date('2026-08-31T23:30:00Z'));
    try {
      expect(selection(new URLSearchParams(), 'PR').range.get('from')).toBe('2026-07-01');
      expect(selection(new URLSearchParams(), 'MCM').range.get('from')).toBe('2026-09-01');
      expect(subset(feedback, new URLSearchParams('period=all'))).toHaveLength(2);
      expect(subset(feedback, new URLSearchParams('from=2026-05-01'))).toEqual([]);
    } finally { clock.useRealTimers(); }
  });
  it('resolves an internal action to the positive overview without requesting private endpoints', async () => {
    open('mode=executive&focus=highlights&page=actions&record=secret&period=all');
    expect(await screen.findByText('1 of 2 positive')).toBeVisible();
    expect(screen.getByText('0.0%')).toBeVisible();
    expect(screen.getAllByText(/Read failed/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Actions|Private user|Internal executive/)).toBeNull();
    for (const [url] of vi.mocked(readLearnerJson).mock.calls) {
      expect(url).toMatch(/hub\/(sessions|history|feedback|teaching|calls)\/\?focus=highlights$/);
    }
    fireEvent.click(screen.getByText('1 of 2 positive'));
    expect(screen.getByRole('combobox', {name:'Form type'})).toHaveValue('A');
    expect(screen.getByRole('button',{ name: 'View evidence' })).toBeVisible();
    fireEvent.click(screen.getByText('Internal Quality'));
    expect(screen.getByText('Internal executive overview')).toBeVisible();
  });
  it('keeps the full rail in Quality & Impact and restores the original internal header and period', async () => {
    open('mode=executive&focus=highlights&page=centre-admin&period=all');
    const rail = within(screen.getByRole('complementary'));
    expect(rail.getAllByRole('link')).toHaveLength(26);
    expect(screen.getByRole('heading', { name: 'Admin & import' })).toBeVisible();
    expect(screen.queryByText('Internal executive overview')).toBeNull();
    expect(rail.getByRole('link', { name: 'Admin & import' })).toHaveAttribute('aria-current', 'page');
    expect(readLearnerJson).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Internal Quality'));
    expect(screen.queryByRole('complementary')).toBeNull();
    expect(screen.getByText('Internal executive overview')).toBeVisible();
    fireEvent.click(screen.getByText('Session Quality'));
    expect(screen.getByText('Internal executive sessions')).toBeVisible();
    expect(readLearnerJson).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Quality & Impact'));
    expect(await screen.findByText('1 of 2 positive')).toBeVisible();
    expect(screen.getByLabelText('Reporting period')).toHaveValue('all');
    expect(within(screen.getByRole('complementary')).getAllByRole('link')).toHaveLength(26);
  });
  it('keeps results on the applied dates until a valid range is submitted, then restores defaults', async () => {
    open('mode=executive&focus=highlights&page=overview&period=all');
    expect(await screen.findByText('1 of 2 positive')).toBeVisible();
    fireEvent.change(screen.getByLabelText('Reporting period'), { target: { value: 'custom' } });
    const from = screen.getByLabelText('From (UK date)');
    const to = screen.getByLabelText('To (UK date)');
    const apply = () => screen.getByRole('button', { name: 'Apply dates' });
    expect(from).toHaveValue('');
    expect(apply()).toBeDisabled();
    fireEvent.change(from, { target: { value: '2026-01-13' } });
    fireEvent.change(to, { target: { value: '2026-01-12' } });
    expect(to).toHaveAttribute('aria-invalid', 'true');
    expect(apply()).toBeDisabled();
    fireEvent.change(to, { target: { value: '2026-01-13' } });
    expect(screen.getByText('1 of 2 positive')).toBeVisible();
    expect(screen.getByText('Applied · All time')).toBeVisible();
    fireEvent.click(apply());
    expect(screen.getByText('No eligible responses in this period.')).toBeVisible();
    expect(screen.getByText('Applied · 13 Jan 2026 – 13 Jan 2026')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Reset dates' }));
    expect(screen.getByLabelText('Reporting period')).toHaveValue('');
    expect(screen.getByText('1 of 2 positive')).toBeVisible();
  });
  it('keeps both ends of a rapidly edited date range across sidebar navigation after Apply dates', async () => {
    open('mode=executive&focus=highlights&page=overview&from=2026-01-10');
    const from = screen.getByLabelText('From (UK date)');
    const to = screen.getByLabelText('To (UK date)');
    act(() => {
      fireEvent.change(from, { target: { value: '2026-01-01' } });
      fireEvent.change(to, { target: { value: '2026-01-31' } });
    });
    fireEvent.click(screen.getByRole('button', { name: 'Apply dates' }));
    const rail = within(screen.getByRole('complementary'));
    fireEvent.click(rail.getByText('Reading list'));
    fireEvent.click(rail.getByText('Overview'));
    expect(await screen.findByLabelText('From (UK date)')).toHaveValue('2026-01-01');
    expect(screen.getByLabelText('To (UK date)')).toHaveValue('2026-01-31');
  });
  it.each(['manager','team','executive'])('leaves normal %s navigation unchanged', mode => {
    open('mode=' + mode);
    expect(screen.getByText(new RegExp('Internal ' + mode))).toBeVisible();
    expect(screen.queryByText('Evidence Centre')).toBeNull();
    expect(readLearnerJson).not.toHaveBeenCalled();
  });
});
