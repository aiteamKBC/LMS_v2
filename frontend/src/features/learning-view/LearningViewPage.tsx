import { ArrowRight, LayoutPanelTop, Sparkles } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { rememberLearningViewSelection, type LearningView } from './session';
import styles from './learningView.module.css';

const options: Array<{
  view: LearningView;
  title: string;
  description: string;
  destination: string;
  icon: typeof LayoutPanelTop;
}> = [
  {
    view: 'tab',
    title: 'Tab View',
    description: 'Continue with the familiar learner portal and its existing navigation.',
    destination: '/learner/home',
    icon: LayoutPanelTop,
  },
  {
    view: 'studio',
    title: 'Studio View',
    description: 'Enter the new focused learning space as it grows into the Studio experience.',
    destination: '/studio',
    icon: Sparkles,
  },
];

export default function LearningViewPage() {
  const { auth } = useAuth();
  const navigate = useNavigate();
  const account = auth.account;

  const choose = (view: LearningView, destination: string) => {
    if (!account) return;
    rememberLearningViewSelection(account.id, view);
    navigate(destination);
  };

  return (
    <main className={styles.page}>
      <section className={styles.panel} aria-labelledby="learning-view-title">
        <img className={styles.logo} src="/assets/kbc-logo.png" alt="Kent Business College" />
        <div className={styles.intro}>
          <p className={styles.eyebrow}>Learner portal</p>
          <h1 id="learning-view-title">How would you like to learn today?</h1>
          <p>Choose a view for this sign-in session. You can switch again at any time.</p>
        </div>
        <div className={styles.options} aria-label="Learning view options">
          {options.map(option => {
            const Icon = option.icon;
            return (
              <button key={option.view} type="button" className={styles.option}
                onClick={() => choose(option.view, option.destination)}>
                <span className={styles.icon}><Icon aria-hidden="true" /></span>
                <span className={styles.copy}>
                  <strong>{option.title}</strong>
                  <span>{option.description}</span>
                </span>
                <ArrowRight className={styles.arrow} aria-hidden="true" />
              </button>
            );
          })}
        </div>
      </section>
    </main>
  );
}

