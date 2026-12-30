import { useId, useState, type ReactNode } from 'react';
import { ChevronDown, SlidersHorizontal } from 'lucide-react';
import { useHubQuery } from './location';
import styles from './QualityHub.module.css';

export function ManagerFilters({ leading, children, extraKeys = [] }: { leading: ReactNode; children: ReactNode; extraKeys?: string[] }) {
  const { params } = useHubQuery();
  const active = ['coach', 'from', 'to', 'status', ...extraKeys].filter(key => params.get(key)).length
    + Number(params.has('criteria') && params.get('criteria') !== 'new')
    + Number(params.has('meetings') && params.get('meetings') !== 'ended');
  const [expanded, setExpanded] = useState(active > 0);
  const id = useId();
  return <section className={styles.managerFilterPanel} aria-label="Report filters">
    <div className={styles.managerFilterBar}>
      {leading}
      <button className={styles.secondaryButton} type="button" aria-expanded={expanded} aria-controls={id}
        onClick={() => setExpanded(value => !value)}>
        <SlidersHorizontal size={17} aria-hidden="true" />
        {expanded ? 'Fewer filters' : 'More filters'}{active > 0 && ` (${active})`}
        <ChevronDown size={15} aria-hidden="true" style={{ transform: expanded ? 'rotate(180deg)' : undefined }} />
      </button>
    </div>
    <div id={id} className={styles.managerExtraFilters} hidden={!expanded}>{children}</div>
  </section>;
}
