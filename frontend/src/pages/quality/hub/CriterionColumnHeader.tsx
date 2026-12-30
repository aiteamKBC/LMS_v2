import { useId, useLayoutEffect, useRef, useState } from 'react';
import css from './SessionList.module.css';

/** A top-layer tooltip can escape the table's scroll area, including inside a dialog. */
export function CriterionColumnHeader({ label }: { label: string }) {
  const id = useId();
  const trigger = useRef<HTMLSpanElement>(null);
  const tooltip = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  const show = () => {
    const element = trigger.current;
    if (element && element.scrollHeight > element.clientHeight + 1) setOpen(true);
  };
  useLayoutEffect(() => {
    const tip = tooltip.current, anchor = trigger.current;
    if (!open || !tip || !anchor) return;
    tip.showPopover?.();
    const bounds = anchor.getBoundingClientRect();
    const center = bounds.left + bounds.width / 2;
    const left = Math.max(12, Math.min(center - tip.offsetWidth / 2, window.innerWidth - tip.offsetWidth - 12));
    const above = bounds.bottom + tip.offsetHeight + 12 > window.innerHeight;
    tip.style.left = `${left}px`;
    tip.style.top = `${Math.max(12, above ? bounds.top - tip.offsetHeight - 10 : bounds.bottom + 10)}px`;
    tip.style.setProperty('--tooltip-arrow', `${Math.max(12, Math.min(tip.offsetWidth - 12, center - left))}px`);
    tip.dataset.placement = above ? 'above' : 'below';
    const dismiss = () => setOpen(false);
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      dismiss();
    };
    window.addEventListener('resize', dismiss);
    window.addEventListener('scroll', dismiss, true);
    document.addEventListener('keydown', escape, true);
    return () => {
      window.removeEventListener('resize', dismiss);
      window.removeEventListener('scroll', dismiss, true);
      document.removeEventListener('keydown', escape, true);
    };
  }, [open]);
  return <span className={css.columnHeader} onMouseEnter={show} onMouseLeave={() => setOpen(false)}>
    <span ref={trigger} className={css.columnLabel} tabIndex={0} aria-describedby={open ? id : undefined}
      onFocus={show} onBlur={() => setOpen(false)}>{label}</span>
    {open && <span ref={tooltip} id={id} role="tooltip" popover="manual" className={css.columnTooltip}>{label}</span>}
  </span>;
}
