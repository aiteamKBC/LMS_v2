/** Studio-only artwork; no timers, network reads or minimum artificial delay. */
export function StudioLoading({ label = 'Loading Studio content…', compact = false, ariaLabel }: {
  label?: string; compact?: boolean; ariaLabel?: string;
}) {
  return <div role="status" aria-live="polite" aria-busy="true" aria-label={ariaLabel ?? label}
    data-studio-loading className={compact
      ? 'flex items-center gap-3 py-3 text-sm'
      : 'flex min-h-[min(55vh,28rem)] flex-col items-center justify-center gap-3 px-6 py-8 text-center text-sm'}>
    <picture aria-hidden="true" className="shrink-0">
      <source media="(prefers-reduced-motion: reduce)" srcSet="/assets/studio-loading-static.svg" />
      <img src="/assets/studio-loading.svg" alt="" width={compact ? 64 : 224} height={compact ? 64 : 224}
        className={compact ? 'h-16 w-16' : 'h-48 w-48 sm:h-56 sm:w-56'} />
    </picture>
    <span>{label}</span>
  </div>;
}
