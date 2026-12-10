import type { ReactNode } from 'react';
import styles from './studioPrimitives.module.css';

interface StudioPageHeaderProps {
  eyebrow: string;
  title: string;
  description: string;
  action?: ReactNode;
  compact?: boolean;
}

export function StudioPageHeader({ eyebrow, title, description, action, compact = false }: StudioPageHeaderProps) {
  return (
    <header className={[styles.pageHeader, compact ? styles.pageHeaderCompact : ''].filter(Boolean).join(' ')}>
      <div>
        <p className={styles.eyebrow}>{eyebrow}</p>
        <h1>{title}</h1>
        <p className={styles.description}>{description}</p>
      </div>
      {action && <div className={styles.headerAction}>{action}</div>}
    </header>
  );
}
