import { formatCompactDate } from "@/pages/curriculum/recordings/utils";
import { CalendarDays, CircleCheck, Download, TriangleAlert, ChartNoAxesColumnIncreasing, ChevronRight } from 'lucide-react';
import styles from '../Recordings.module.css';

interface SummaryChipsProps {
  dayIso: string;
  periodLabel?: string;
  isToday: boolean;
  lecturesToday: number;
  readyCount: number;
  attentionCount: number;
}

export default function SummaryChips({
  dayIso,
  periodLabel,
  isToday,
  lecturesToday,
  readyCount,
  attentionCount,
}: SummaryChipsProps) {
  return (
    <div className={styles.summaryCards} aria-label="Session recording summary">
      <span className="inline-flex items-center gap-2 rounded-full border border-background-200 bg-background-50 px-3 py-1.5 text-sm">
        <i className="text-primary-600" aria-hidden="true"><CalendarDays size={18} /></i>
        <span className="font-heading font-bold text-foreground-950">{lecturesToday}</span>
        <span className="text-foreground-600">
          {periodLabel || (isToday ? "Lectures today" : `Lectures on ${formatCompactDate(dayIso)}`)}
        </span>
        <ChartNoAxesColumnIncreasing className={styles.summaryDetail} size={22} aria-hidden="true" />
      </span>

      <span className="inline-flex items-center gap-2 rounded-full border border-accent-200 bg-accent-50 px-3 py-1.5 text-sm">
        <i className="text-accent-700" aria-hidden="true"><Download size={24} /></i>
        <span className="font-heading font-bold text-accent-900">{readyCount}</span>
        <span className="text-accent-800">Ready to download</span>
        <CircleCheck className={styles.summaryDetail} size={19} aria-hidden="true" />
      </span>

      <span className="inline-flex items-center gap-2 rounded-full border border-amber-200 bg-amber-50 px-3 py-1.5 text-sm">
        <i className="text-amber-700" aria-hidden="true"><TriangleAlert size={24} /></i>
        <span className="font-heading font-bold text-amber-900">{attentionCount}</span>
        <span className="text-amber-800">Need attention</span>
        <ChevronRight className={styles.summaryDetail} size={20} aria-hidden="true" />
      </span>
    </div>
  );
}
