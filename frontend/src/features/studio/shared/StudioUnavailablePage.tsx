import { ArrowLeft, ArrowRight, Construction } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { rememberLearningViewSelection } from '@/features/learning-view/session';
import { StudioPageHeader } from './StudioPageHeader';
import styles from './studioUnavailable.module.css';
import { studioHomeHref } from '../learning/model';

interface StudioUnavailablePageProps {
  title: string;
  description: string;
  tabDestination?: string;
  tabLabel?: string;
}

export default function StudioUnavailablePage({
  title,
  description,
  tabDestination,
  tabLabel,
}: StudioUnavailablePageProps) {
  const { auth } = useAuth();

  const switchToTab = () => {
    if (auth.account) rememberLearningViewSelection(auth.account.id, 'tab');
  };

  return (
    <div>
      <StudioPageHeader eyebrow="Studio destination" title={title} description={description} />
      <section className={styles.emptyState} aria-labelledby="studio-unavailable-title">
        <span className={styles.icon}><Construction aria-hidden="true" /></span>
        <p className={styles.status}>Not yet available in Studio</p>
        <h2 id="studio-unavailable-title">This part of the Studio journey is being prepared.</h2>
        <p>
          No learner content or progress has been created for this preview. Your existing records and tools remain
          unchanged in Tab View.
        </p>
        <div className={styles.actions}>
          <Link className={styles.secondaryAction} to={studioHomeHref()}><ArrowLeft aria-hidden="true" />Return to Studio Home</Link>
          {tabDestination && (
            <Link className={styles.primaryAction} to={tabDestination} onClick={switchToTab}>
              {tabLabel || 'Continue in Tab View'}<ArrowRight aria-hidden="true" />
            </Link>
          )}
        </div>
      </section>
    </div>
  );
}
