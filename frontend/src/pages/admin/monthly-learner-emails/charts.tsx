// Charts for the Monthly Learner Emails report.
//
// Missing history is never drawn as zero: a month without open tracking is a
// gap in the open-rate line (connectNulls=false) and a labelled "Not tracked"
// stage in the funnel. Every chart has a table view, and colour is never the
// only carrier of identity (legend + direct labels).
import {
  Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import type { FunnelStage, TrendPoint } from '@/api/monthlyLearnerEmails';
import { useTheme } from '@/hooks/useTheme';
import { count, monthLabel, percent, TRACKING_LABEL } from './labels';

// Series colours, selected per theme and validated with the dataviz palette
// checker: light (#7c3aed / #0d9488) on the light surface, CVD ΔE 21.0; dark
// (#8b5cf6 / #0fa595) on the dark surface #1A1A22, CVD ΔE 20.0. Purple matches
// the console's existing chart colour. Grid, ticks and cursors use the theme
// tokens, as other LMS charts do (components/qms/RagTrendChart.tsx).
const SERIES = {
  light: { send: '#7c3aed', open: '#0d9488' },
  dark: { send: '#8b5cf6', open: '#0fa595' },
} as const;
type SeriesColors = { send: string; open: string };
const GRID = 'oklch(var(--background-200))';
const CURSOR = 'oklch(var(--background-300))';
const SURFACE = 'oklch(var(--background-50))';
const TICK = { fill: 'oklch(var(--foreground-600))', fontSize: 11 };

function useSeriesColors(): SeriesColors {
  return SERIES[useTheme().theme];
}

interface TooltipEntry { dataKey?: string | number; name?: string; value?: number | null; color?: string; payload?: TrendPoint }

function TrendTooltip({ active, payload, label, colors }: {
  active?: boolean; payload?: TooltipEntry[]; label?: string; colors: SeriesColors;
}) {
  if (!active || !payload?.length) return null;
  const point = payload[0]?.payload;
  return (
    <div className="rounded-lg border border-background-200 bg-background-50 px-3 py-2 text-[12px] shadow-sm">
      <p className="text-[11px] font-semibold uppercase tracking-wider text-foreground-600">{monthLabel(label, 'long')}</p>
      <ul className="mt-1.5 space-y-1">
        <li className="flex items-center gap-2 text-foreground-800">
          <span className="h-2 w-2 rounded-full" style={{ backgroundColor: colors.send }} aria-hidden="true" />
          Send success <span className="ml-auto pl-3 font-semibold">{percent(point?.sendSuccessRate)}</span>
        </li>
        <li className="flex items-center gap-2 text-foreground-800">
          <span className="h-2 w-2 rounded-full" style={{ backgroundColor: colors.open }} aria-hidden="true" />
          Unique open rate
          <span className="ml-auto pl-3 font-semibold">
            {point?.uniqueOpenRate == null ? TRACKING_LABEL[point?.trackingState ?? 'not_tracked'] : percent(point.uniqueOpenRate)}
          </span>
        </li>
      </ul>
      {point && (
        <p className="mt-1.5 border-t border-background-200 pt-1.5 text-foreground-600">
          {count(point.sent)} accepted of {count(point.recipients)} recipients
        </p>
      )}
    </div>
  );
}

function Legend({ colors }: { colors: SeriesColors }) {
  return (
    <ul className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-1">
      {[{ label: 'Send success rate', color: colors.send }, { label: 'Unique open rate (tracked sends)', color: colors.open }].map(item => (
        <li key={item.label} className="flex items-center gap-1.5 text-[11px] text-foreground-700">
          <span className="h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: item.color }} aria-hidden="true" />
          {item.label}
        </li>
      ))}
    </ul>
  );
}

export function TrendTable({ trends }: { trends: TrendPoint[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[12px]">
        <caption className="sr-only">Monthly campaign performance</caption>
        <thead>
          <tr className="border-b border-foreground-400/50 text-left text-[10px] uppercase tracking-wider text-foreground-400">
            <th scope="col" className="px-3 py-2 font-medium">Month</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Recipients</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Accepted by Gmail</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Failed (final)</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Retry scheduled</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Uncertain</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Send success</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Tracked sent</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Unique opened</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Unique open rate</th>
          </tr>
        </thead>
        <tbody>
          {trends.map(point => {
            const untracked = point.uniqueOpenRate == null;
            return (
              <tr key={point.month} className="border-b border-background-100/50">
                <th scope="row" className="px-3 py-2 text-left font-medium text-foreground-800">{monthLabel(point.month)}</th>
                <td className="px-3 py-2 text-right tabular-nums">{count(point.recipients)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{count(point.sent)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{count(point.failed)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{count(point.retryScheduled)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{count(point.uncertain)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{percent(point.sendSuccessRate)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{untracked ? TRACKING_LABEL[point.trackingState] : count(point.trackedSent)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{untracked ? '—' : count(point.uniqueOpened)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{untracked ? '—' : percent(point.uniqueOpenRate)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** Send success and unique open rate by month, on one 0–100% axis. */
export function TrendChart({ trends }: { trends: TrendPoint[] }) {
  const colors = useSeriesColors();
  const summary = trends
    .map(p => `${monthLabel(p.month)}: send success ${percent(p.sendSuccessRate)}, open rate ${p.uniqueOpenRate == null ? 'not tracked' : percent(p.uniqueOpenRate)}`)
    .join('; ');
  return (
    <div>
      <Legend colors={colors} />
      <div className="h-[260px] w-full" role="img" aria-label={`Monthly campaign rates. ${summary}.`}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={trends} margin={{ top: 8, right: 16, bottom: 4, left: 0 }}>
            <CartesianGrid vertical={false} stroke={GRID} strokeDasharray="3 3" />
            <XAxis dataKey="month" tickFormatter={value => monthLabel(String(value))} tick={TICK} tickLine={false} axisLine={false} />
            <YAxis domain={[0, 100]} tickFormatter={value => `${value}%`} tick={TICK} tickLine={false} axisLine={false} width={44} />
            <Tooltip content={<TrendTooltip colors={colors} />} cursor={{ stroke: CURSOR, strokeDasharray: '4 4' }} isAnimationActive={false} />
            <Line dataKey="sendSuccessRate" name="Send success rate" stroke={colors.send} strokeWidth={2}
              dot={{ r: 4, fill: SURFACE, stroke: colors.send, strokeWidth: 2 }} activeDot={{ r: 6, stroke: SURFACE, strokeWidth: 2 }}
              connectNulls={false} isAnimationActive={false} />
            <Line dataKey="uniqueOpenRate" name="Unique open rate" stroke={colors.open} strokeWidth={2}
              dot={{ r: 4, fill: SURFACE, stroke: colors.open, strokeWidth: 2 }} activeDot={{ r: 6, stroke: SURFACE, strokeWidth: 2 }}
              connectNulls={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/**
 * Recipients -> accepted -> tracked -> opened. A stage with no data shows a
 * dashed empty track and "Not tracked" instead of a zero-length bar.
 */
export function Funnel({ stages }: { stages: FunnelStage[] }) {
  const colors = useSeriesColors();
  const top = Math.max(1, ...stages.map(stage => stage.value ?? 0));
  return (
    <ol className="space-y-3" aria-label="Email engagement funnel">
      {stages.map((stage, index) => {
        const previous = index > 0 ? stages[index - 1].value : null;
        const share = stage.value != null && previous ? (stage.value / previous) * 100 : null;
        return (
          <li key={stage.key}>
            <div className="mb-1 flex items-baseline justify-between gap-3 text-[12px]">
              <span className="font-medium text-foreground-700">{stage.label}</span>
              <span className="tabular-nums text-foreground-800">
                {stage.value == null ? (
                  <span className="font-semibold text-amber-700">Not tracked</span>
                ) : (
                  <>
                    <span className="font-semibold">{count(stage.value)}</span>
                    {share != null && <span className="ml-2 text-[11px] text-foreground-400">{percent(share)} of previous</span>}
                  </>
                )}
              </span>
            </div>
            {stage.value == null ? (
              <div className="h-3 rounded-full border border-dashed border-amber-300 bg-amber-50/40" aria-hidden="true" />
            ) : (
              <div className="h-3 rounded-full bg-background-100" aria-hidden="true">
                <div className="h-3 rounded-full" style={{ width: `${Math.max((stage.value / top) * 100, stage.value > 0 ? 1 : 0)}%`, backgroundColor: colors.send }} />
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}

/** Retained unsubscribe records by the month they were made. */
export function UnsubscribeTrendChart({ trend }: { trend: { month: string; count: number }[] }) {
  const colors = useSeriesColors();
  return (
    <div className="h-[200px] w-full" role="img"
      aria-label={`Retained unsubscribe records by month. ${trend.map(p => `${monthLabel(p.month)}: ${p.count}`).join('; ')}.`}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={trend} margin={{ top: 16, right: 16, bottom: 4, left: 0 }}>
          <CartesianGrid vertical={false} stroke={GRID} strokeDasharray="3 3" />
          <XAxis dataKey="month" tickFormatter={value => monthLabel(String(value))} tick={TICK} tickLine={false} axisLine={false} />
          <YAxis allowDecimals={false} tick={TICK} tickLine={false} axisLine={false} width={36} />
          <Tooltip
            cursor={{ fill: 'oklch(var(--background-100))' }}
            isAnimationActive={false}
            formatter={value => [count(Number(value)), 'Retained records']}
            labelFormatter={value => monthLabel(String(value), 'long')}
          />
          <Bar dataKey="count" name="Retained records" fill={colors.send} radius={[4, 4, 0, 0]} maxBarSize={48} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
