import { CheckCircle2, Circle, Timer } from "lucide-react";
import cn from "clsx";

export function ProgressBar({ value, className, tone = "bg-primary" }: { value: number; className?: string; tone?: string }) {
  return (
    <div className={cn("h-1.5 w-full overflow-hidden rounded-full bg-secondary", className)} role="progressbar" aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}>
      <div className={cn("h-full rounded-full transition-[width] duration-500", tone)} style={{ width: `${Math.min(100, Math.max(0, value))}%` }} />
    </div>
  );
}

export function StatusPill({ done, label }: { done: boolean; label?: string | undefined }) {
  return (
    <span className={cn("inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium", done ? "bg-secondary text-primary" : "bg-muted text-muted-foreground")}>
      {done ? <CheckCircle2 className="h-3.5 w-3.5" /> : <Circle className="h-3.5 w-3.5" />}
      {label ?? (done ? "Completed" : "Not started")}
    </span>
  );
}

export function Duration({ minutes }: { minutes: number | null }) {
  if (minutes == null) return null;
  return (
    <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
      <Timer className="h-3.5 w-3.5" />
      {minutes.toLocaleString('en-GB', { maximumFractionDigits: 1 })} min
    </span>
  );
}

