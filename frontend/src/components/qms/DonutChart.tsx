import { useId, useState } from "react";
import { formatNumber, formatPct } from "@/lib/qms";
import styles from "./DonutChart.module.css";

export interface DonutDatum {
  label: string;
  value: number;
  color: string;
}

interface DonutChartProps {
  data: DonutDatum[];
  centerLabel: string;
  centerValue?: string;
  emptyLabel?: string;
  ariaLabel: string;
  showAllItems?: boolean;
  showValues?: boolean;
  valueLabel?: string;
}

function arcPath(start: number, sweep: number) {
  const gap = Math.min(1.5, sweep / 5);
  const from = (start + gap / 2 - 90) * Math.PI / 180;
  const to = (start + sweep - gap / 2 - 90) * Math.PI / 180;
  return `M ${100 + 78 * Math.cos(from)} ${100 + 78 * Math.sin(from)} A 78 78 0 ${sweep - gap > 180 ? 1 : 0} 1 ${100 + 78 * Math.cos(to)} ${100 + 78 * Math.sin(to)}`;
}

export default function DonutChart({
  data,
  centerLabel,
  centerValue,
  emptyLabel = "No records in scope",
  ariaLabel,
  showAllItems = false,
  showValues = true,
  valueLabel = "records",
}: DonutChartProps) {
  const [activeLabel, setActiveLabel] = useState<string | null>(null);
  const tooltipId = useId();
  const total = data.reduce((sum, item) => sum + item.value, 0);
  const visible = showAllItems ? data : data.filter((item) => item.value > 0);
  const active = total > 0 ? data.find((item) => item.label === activeLabel) : undefined;
  let cursor = 0;
  const segments = data.filter((item) => item.value > 0).map((item) => {
    const sweep = total ? item.value / total * 360 : 0;
    const path = arcPath(cursor, sweep);
    cursor += sweep;
    return { ...item, path };
  });
  const detail = (item: DonutDatum) => `${item.label}: ${formatNumber(item.value)} ${valueLabel} (${total ? formatPct(item.value / total * 100) : "0%"})`;

  return (
    <div className={styles.chart} onKeyDown={(event) => { if (event.key === "Escape") setActiveLabel(null); }}>
      <div className={styles.plot}>
        <svg viewBox="0 0 200 200" role="group" aria-label={ariaLabel} className={styles.ring}>
          <circle cx="100" cy="100" r="78" fill="none" stroke="oklch(var(--background-200))" strokeWidth="20" />
          {segments.map((item) => (
            <path
              key={item.label}
              d={item.path}
              fill="none"
              stroke={item.color}
              className={styles.segment}
              data-active={active?.label === item.label}
              data-muted={Boolean(active && active.label !== item.label)}
              tabIndex={0}
              role="button"
              aria-label={detail(item)}
              aria-describedby={active?.label === item.label ? tooltipId : undefined}
              onMouseEnter={() => setActiveLabel(item.label)}
              onMouseLeave={() => setActiveLabel(null)}
              onFocus={() => setActiveLabel(item.label)}
              onBlur={() => setActiveLabel(null)}
              onClick={() => setActiveLabel(item.label)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  setActiveLabel(item.label);
                }
              }}
            />
          ))}
        </svg>
        <div className={styles.center} aria-hidden="true">
          <strong style={active ? { color: active.color } : undefined}>{active ? formatNumber(active.value) : centerValue ?? formatNumber(total)}</strong>
          <span>{active?.label ?? centerLabel}</span>
        </div>
        {active && (
          <div id={tooltipId} role="tooltip" className={styles.tooltip}>
            <span className={styles.swatch} style={{ backgroundColor: active.color }} />
            <span><strong>{active.label}</strong><br />{formatNumber(active.value)} {valueLabel} · {total ? formatPct(active.value / total * 100) : "0%"}</span>
          </div>
        )}
      </div>

      <div className={styles.legend}>
        {visible.length && total ? (
          <ul>
            {visible.map((item) => (
              <li key={item.label}>
                <button
                  type="button"
                  className={styles.legendItem}
                  data-active={active?.label === item.label}
                  aria-label={detail(item)}
                  aria-describedby={active?.label === item.label ? tooltipId : undefined}
                  onMouseEnter={() => setActiveLabel(item.label)}
                  onMouseLeave={() => setActiveLabel(null)}
                  onFocus={() => setActiveLabel(item.label)}
                  onBlur={() => setActiveLabel(null)}
                  onClick={() => setActiveLabel(item.label)}
                >
                  <span className={styles.swatch} style={{ backgroundColor: item.color }} />
                  <span className={styles.label}>{item.label}</span>
                  {showValues && <strong>{formatNumber(item.value)}</strong>}
                  <span className={styles.percent}>{formatPct(item.value / total * 100)}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : <p className={styles.empty}>{emptyLabel}</p>}
        {total > 0 && <p className={styles.hint}>Hover or select a segment to explore</p>}
      </div>
    </div>
  );
}
