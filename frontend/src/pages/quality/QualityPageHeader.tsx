import type { ReactNode } from 'react';
import styles from './QualityLayout.module.css';

export function QualityPageHeader({ title, description, eyebrow = 'Quality assurance', children, actions }: {
  title: ReactNode;
  description: ReactNode;
  eyebrow?: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
}) {
  return <header className={styles.hero}>
    <div className={styles.copy}>
      <p className={styles.eyebrow}>{eyebrow}</p>
      <h1 className={styles.title}>{title}</h1>
      <p className={styles.description}>{description}</p>
      {children}
    </div>
    <img className={styles.visual} src={`${import.meta.env.BASE_URL}assets/executive-overview-banner.webp`}
      width={1200} height={800} alt="" aria-hidden="true" decoding="async" />
    {actions && <div className={styles.actions}>{actions}</div>}
  </header>;
}
