import { useId, useState, useRef } from 'react';
import { percent } from './previewData';
import { segments } from './chartPalette';
import type { ReactNode } from 'react';
import { Maximize2, X } from 'lucide-react';
import { Panel, DataTable } from './ui';
import styles from './QualityHub.module.css';

function Empty({ children }: { children: ReactNode }) {
  return <p className={styles.empty}>{children}</p>;
}
export type ChartSegment = { key: string; label: string; colour: string };
export function HorizontalBars({
  rows,
  segments,
  percentScale = false,
}: {
  rows: { label: string; values: number[] }[];
  segments: ChartSegment[];
  percentScale?: boolean;
}) {
  const maximum = percentScale
    ? 100
    : Math.ceil(Math.max(4, ...rows.map((r) => r.values.reduce((a, b) => a + b, 0))) / 4) * 4;
  return (
    <div>
      <div className={styles.legend}>
        {segments.map((s) => (
          <span className={styles.legendItem} key={s.key}>
            <i className={styles.swatch} style={{ background: s.colour }} />
            {s.label}
          </span>
        ))}
      </div>
      <div className={styles.stackedRows}>
        {rows.map((r) => {
          const total = r.values.reduce((a, b) => a + b, 0);
          return (
            <div key={r.label} className={styles.barRow}>
              <span className="text-right text-xs">{r.label}</span>
              <div
                className={styles.barTrack}
                role="img"
                aria-label={`${r.label}: ${segments.map((s, i) => `${s.label} ${r.values[i] ?? 0}`).join(', ')}`}
              >
                {segments.map((s, i) => (
                  <span
                    key={s.key}
                    style={{
                      background: s.colour,
                      width: `${percentScale ? (total ? ((r.values[i] ?? 0) / total) * 100 : 0) : ((r.values[i] ?? 0) / maximum) * 100}%`,
                    }}
                    title={`${s.label}: ${r.values[i] ?? 0}`}
                  />
                ))}
              </div>
              <span className="text-right text-xs tabular-nums">{total.toLocaleString()}</span>
            </div>
          );
        })}
      </div>
      {!rows.length && <Empty>No results in this scope.</Empty>}
      <div className={styles.barAxis + ' text-[11px] text-muted-foreground'}>
        {[0, 0.25, 0.5, 0.75, 1].map((n) => (
          <span key={n}>{percentScale ? `${n * 100}%` : Math.round(n * maximum).toLocaleString()}</span>
        ))}
      </div>
    </div>
  );
}
export function MonthlyBars({
  rows,
  segments,
}: {
  rows: { period: string; values: number[] }[];
  segments: ChartSegment[];
}) {
  const selected = rows.slice(-10),
    max = Math.max(1, ...selected.map((r) => r.values.reduce((a, b) => a + b, 0)));
  if (!selected.length) return <Empty>No dated results in this scope.</Empty>;
  const step = 500 / selected.length;
  return (
    <div>
      <div className={styles.legend}>
        {segments.map((s) => (
          <span key={s.key} className={styles.legendItem}>
            <i className={styles.swatch} style={{ background: s.colour }} />
            {s.label}
          </span>
        ))}
      </div>
      <svg viewBox="0 0 560 270" className={styles.monthlyBars} role="img" aria-label="Monthly totals">
        <title>
          {selected
            .map((r) => `${r.period}: ${segments.map((s, i) => `${s.label} ${r.values[i]}`).join(', ')}`)
            .join('; ')}
        </title>
        {[0, 0.25, 0.5, 0.75, 1].map((n) => (
          <g key={n}>
            <line x1="42" x2="550" y1={230 - n * 200} y2={230 - n * 200} stroke="var(--border)" />
            <text x="35" y={234 - n * 200} textAnchor="end" fontSize="12" fill="var(--muted-foreground)">
              {Math.round(n * max)}
            </text>
          </g>
        ))}
        {selected.map((r, i) => {
          let used = 0;
          return (
            <g key={r.period}>
              {segments.map((s, j) => {
                const height = ((r.values[j] ?? 0) / max) * 200;
                used += height;
                return (
                  <rect
                    key={s.key}
                    x={45 + i * step + step * 0.2}
                    y={230 - used}
                    width={step * 0.6}
                    height={height}
                    fill={s.colour}
                  >
                    <title>
                      {r.period} · {s.label}: {r.values[j] ?? 0}
                    </title>
                  </rect>
                );
              })}
              <text
                x={45 + i * step + step * 0.5}
                y="254"
                textAnchor="middle"
                fontSize="11"
                fill="var(--muted-foreground)"
              >
                {new Date(`${r.period}-01T12:00:00Z`).toLocaleDateString('en-GB', {
                  month: 'short',
                  year: '2-digit',
                  timeZone: 'Europe/London',
                })}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
export function RateTrend({
  rows,
  label,
  caption = true,
}: {
  rows: { period: string; positive: number; total: number }[];
  label: string;
  caption?: boolean;
}) {
  const [activePeriod, setActivePeriod] = useState<string | null>(null);
  const [pinned, setPinned] = useState(false);
  const tooltipId = useId();
  const values = rows.filter((r) => r.total > 0).slice(-10);
  const active = values.find((r) => r.period === activePeriod);
  const monthLabel = (period: string) =>
    new Date(`${period}-01T12:00:00Z`).toLocaleDateString('en-GB', {
      month: 'long',
      year: 'numeric',
      timeZone: 'Europe/London',
    });
  if (!values.length) return <Empty>No dated results for this scope.</Empty>;
  return (
    <div
      role="group"
      className="relative"
      aria-label={`${label} trend`}
      onMouseLeave={() => {
        if (!pinned) setActivePeriod(null);
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          setPinned(false);
          setActivePeriod(null);
        }
      }}
    >
      <svg viewBox="0 0 560 265" className={styles.trend + ' h-60 w-full'}>
        {[0, 25, 50, 75, 100].map((n) => (
          <g key={n}>
            <line x1="45" x2="540" y1={225 - n * 2} y2={225 - n * 2} stroke="var(--border)" />
            <text x="1" y={229 - n * 2} fontSize="16" fill="var(--muted-foreground)">
              {n}%
            </text>
          </g>
        ))}
        <polyline
          fill="none"
          stroke="var(--primary)"
          strokeWidth="2"
          points={values
            .map(
              (r, i) => `${55 + i * (470 / Math.max(values.length - 1, 1))},${225 - (r.positive / r.total) * 200}`,
            )
            .join(' ')}
        />
        {values.map((r, i) => {
          const x = 55 + (i * 470) / Math.max(values.length - 1, 1),
            y = 225 - (r.positive / r.total) * 200;
          return (
            <g
              key={r.period}
              role="button"
              tabIndex={0}
              data-trend-period={r.period}
              aria-label={`${monthLabel(r.period)}: ${percent(r.positive, r.total)}, ${r.positive} of ${r.total} reports`}
              aria-describedby={activePeriod === r.period ? tooltipId : undefined}
              aria-pressed={pinned && activePeriod === r.period}
              className={styles.trendPoint}
              onPointerEnter={() => {
                if (!pinned) setActivePeriod(r.period);
              }}
              onFocus={() => setActivePeriod(r.period)}
              onBlur={() => {
                if (!pinned) setActivePeriod(null);
              }}
              onClick={() => {
                setActivePeriod(r.period);
                setPinned(true);
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  setActivePeriod(r.period);
                  setPinned(true);
                }
              }}
            >
              {activePeriod === r.period && (
                <line
                  x1={x}
                  x2={x}
                  y1="25"
                  y2="225"
                  stroke="var(--primary)"
                  strokeDasharray="4 4"
                  opacity="0.35"
                />
              )}
              <circle cx={x} cy={y} r={activePeriod === r.period ? 6 : 4} fill="var(--primary)" />
              <rect x={Math.max(42, x - 23)} y="25" width="46" height="205" fill="transparent" />
              {(values.length <= 6 || (i % 2 === 0 && i < values.length - 2) || i === values.length - 1) && (
                <text x={x} y="252" textAnchor="middle" fontSize="16" fill="var(--muted-foreground)">
                  {new Date(`${r.period}-01T12:00:00Z`).toLocaleDateString('en-GB', {
                    month: 'short',
                    year: '2-digit',
                    timeZone: 'Europe/London',
                  })}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <div className={styles.trendDetails}>
        {active ? (
          <div id={tooltipId} role="tooltip" className={styles.trendTooltip}>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <strong>{monthLabel(active.period)}</strong>
              <span className="ml-auto flex items-center gap-1.5 text-muted-foreground">
                <i className="size-2 rounded-full bg-primary" />
                Rated Green by AI
                <strong className="ml-1 tabular-nums text-foreground">
                  {percent(active.positive, active.total)}
                </strong>
              </span>
              {pinned && (
                <button
                  aria-label="Close trend details"
                  onClick={() => {
                    setPinned(false);
                    setActivePeriod(null);
                  }}
                  className={styles.textButton}
                >
                  ×
                </button>
              )}
            </div>
            <p className="mt-1 text-muted-foreground">
              {active.positive.toLocaleString()} green of {active.total.toLocaleString()} analysed
            </p>
          </div>
        ) : (
          <p className="px-2.5 py-2 text-[11px] text-muted-foreground">Hover over a month for details.</p>
        )}
      </div>
      {caption && (
        <p className="mt-1 text-[11px] text-muted-foreground">{label} · Reported months may be partial.</p>
      )}
    </div>
  );
}
export function SentimentDonut({ values }: { values: { label: string; count: number; colour: string }[] }) {
  const total = values.reduce((n, v) => n + v.count, 0);
  let offset = 0;
  if (!total) return <Empty>No completed feedback in this scope.</Empty>;
  return (
    <div className={styles.ringLayout}>
      <svg
        viewBox="0 0 160 160"
        className={styles.sentimentRing}
        role="img"
        aria-label={values.map((v) => `${v.label}: ${v.count}, ${percent(v.count, total)}`).join(', ')}
      >
        <circle cx="80" cy="80" r="60" fill="none" stroke="var(--muted)" strokeWidth="20" />
        {values
          .filter((v) => v.count)
          .map((v) => {
            const length = (v.count / total) * 100,
              start = offset;
            offset += length;
            return (
              <circle
                key={v.label}
                cx="80"
                cy="80"
                r="60"
                pathLength="100"
                fill="none"
                stroke={v.colour}
                strokeWidth="20"
                strokeDasharray={`${length} ${100 - length}`}
                strokeDashoffset={-start}
                transform="rotate(-90 80 80)"
              />
            );
          })}
        <text x="80" y="78" textAnchor="middle" fontSize="24" fontWeight="600" fill="var(--foreground)">
          {total.toLocaleString()}
        </text>
        <text x="80" y="98" textAnchor="middle" fontSize="11" fill="var(--muted-foreground)">
          responses
        </text>
      </svg>
      <ul className={styles.ringLegend}>
        {values.map((v) => (
          <li key={v.label} className={styles.legendItem}>
            <span className={styles.swatch} style={{ background: v.colour }} />
            {v.label}
            <span className="ml-3 font-semibold">{v.count.toLocaleString()}</span>
            <span className="text-muted-foreground">{percent(v.count, total)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

type Month = { period: string; positive: number; total: number };

export function SessionTrend({ rows }: { rows: Month[] }) {
  const modal = useRef<HTMLDialogElement>(null);
  const last = rows.slice(-2);
  const change =
    last.length === 2 ? 100 * (last[1].positive / last[1].total - last[0].positive / last[0].total) : null;
  return (
    <Panel
      title="Session quality trend"
      description="Share of AI reports rated Green, by session month"
      action={
        <button className={styles.iconButton} onClick={() => modal.current?.showModal()} aria-label="Expand trend">
          <Maximize2 size={16} />
        </button>
      }
    >
      <RateTrend rows={rows} label="AI Green share" caption={false} />
      <p className={styles.muted}>
        {change === null
          ? 'More dated reports needed for comparison.'
          : (change > 0 ? '+' : '') +
            change.toFixed(1) +
            ' points vs previous reported month. Months may be partial.'}
      </p>
      <dialog ref={modal} className={styles.trendDialog} aria-label="Session quality trend">
        <div className={styles.panelHeading}>
          <h2>Session quality trend</h2>
          <button className={styles.iconButton} onClick={() => modal.current?.close()} aria-label="Close trend">
            <X size={16} />
          </button>
        </div>
        <RateTrend rows={rows} label="AI Green share" />
        <details>
          <summary>Monthly figures</summary>
          <DataTable headers={['Session month', 'Green reports', 'Completed reports', 'Green share']}>
            {rows.slice(-10).map((r) => (
              <tr key={r.period}>
                <td>{r.period}</td>
                <td>{r.positive}</td>
                <td>{r.total}</td>
                <td>{percent(r.positive, r.total)}</td>
              </tr>
            ))}
          </DataTable>
        </details>
      </dialog>
    </Panel>
  );
}

export function WeeklySentiment({ rows }: { rows: { date: string; sentiment: string }[] }) {
  const weeks = new Map<string, string[]>();
  for (const row of rows) {
    const day = new Date(row.date + 'T12:00:00Z');
    day.setUTCDate(day.getUTCDate() - ((day.getUTCDay() + 6) % 7));
    const monday = day.toISOString().slice(0, 10);
    const ratings = weeks.get(monday) ?? [];
    ratings.push(row.sentiment);
    weeks.set(monday, ratings);
  }
  const shown = [...weeks.keys()].sort().slice(-8);
  const max = Math.max(1, ...shown.map((key) => weeks.get(key)!.length));
  if (!shown.length) return <Empty>No dated responses in this scope.</Empty>;
  return (
    <>
      <ol className={styles.weekly}>
        {shown.map((key) => {
          const values = weeks.get(key)!;
          const counts = segments(['Positive', 'Neutral', 'Negative', 'Unscored']).map((segment) => ({
            ...segment,
            count: values.filter((item) => item === segment.label).length,
          }));
          const caption = key + ' · ' + counts.map((v) => v.count + ' ' + v.label).join(', ');
          return (
            <li key={key} title={caption} aria-label={caption}>
              <span>{values.length}</span>
              <div style={{ height: (165 * values.length) / max }}>
                {counts
                  .filter((v) => v.count)
                  .map((v) => (
                    <span key={v.key} style={{ flex: v.count, background: v.colour }} />
                  ))}
              </div>
              <small>{key.slice(5)}</small>
            </li>
          );
        })}
      </ol>
      <p className={styles.muted}>
        Week commencing (UK) · Latest eight reported weeks. Edge weeks may be partial.
      </p>
    </>
  );
}
