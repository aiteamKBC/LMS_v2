import type { ComponentProps } from 'react';
import { WorkspaceShell } from '@/components/feature/WorkspaceShell';
import styles from './QualityLayout.module.css';

/** Keep quality routes aligned without changing other curriculum screens. */
export function QualityWorkspace({ children, ...props }: ComponentProps<typeof WorkspaceShell>) {
  return <div className={styles.workspace}>
    <WorkspaceShell {...props}><div className={styles.content}>{children}</div></WorkspaceShell>
  </div>;
}
