import { ArrowRight, BookOpen, CalendarDays, ChartNoAxesCombined, ClipboardCheck, ClipboardList, Sparkles } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { rememberLearningViewSelection, type LearningView } from './session';
import styles from './learningView.module.css';
import { StudioEligibilityGate } from './StudioEligibilityGate';

const options: Array<{
  view: LearningView;
  title: string;
  description: string;
  destination: string;
  image: string;
  features: Array<{ label: string; icon: typeof BookOpen }>;
}> = [
  {
    view: 'tab',
    title: 'Tab View',
    description: 'Your familiar learning portal, organised in tabs.',
    destination: '/learner/home',
    image: '/assets/learning-view/tab-study-desk.webp',
    features: [
      { label: 'Training Plan', icon: ClipboardList },
      { label: 'Assignments', icon: ClipboardCheck },
      { label: 'Progress', icon: ChartNoAxesCombined },
    ],
  },
  {
    view: 'studio',
    title: 'Studio View',
    description: 'A focused space to study, explore and reflect.',
    destination: '/studio',
    image: '/assets/learning-view/studio-study-desk.webp',
    features: [
      { label: 'Reading Room', icon: BookOpen },
      { label: 'Weekly Learning', icon: CalendarDays },
      { label: 'AI Tutor', icon: Sparkles },
    ],
  },
];

export default function LearningViewPage() {
  return <StudioEligibilityGate><LearningViewChoices /></StudioEligibilityGate>;
}

function LearningViewChoices() {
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
      <header className={styles.intro}>
        <img className={styles.logo} src="/assets/kbc-logo.png" alt="Kent Business College" />
        <h1 id="learning-view-title">Choose your <em>learning</em> experience</h1>
        <p className={styles.subtitle}>Two ways to learn. Switch anytime.</p>
      </header>
      <section className={styles.options} aria-labelledby="learning-view-title">
          {options.map(option => {
            const studio = option.view === 'studio';
            return (
              <article key={option.view} className={`${styles.card} ${studio ? styles.studioCard : styles.tabCard}`}
                aria-labelledby={`${option.view}-view-title`}>
                <div className={styles.photograph}>
                  <img src={option.image} alt="" width="1728" height="910" fetchPriority="high" />
                  <CardTransition studio={studio} />
                </div>
                <div className={styles.content}>
                  {!studio && <BookOpen className={styles.bookPattern} aria-hidden="true" />}
                  <h2 id={`${option.view}-view-title`}>{studio ? 'Studio' : 'Tab'} <em>View</em></h2>
                  <p className={styles.description}>{option.description}</p>
                  <ul className={styles.features} aria-label={`${option.title} experience`}>
                    {option.features.map(({ label, icon: Icon }) => <li key={label}>
                      <Icon aria-hidden="true" /><span>{label}</span>
                    </li>)}
                  </ul>
                  <button type="button" className={styles.continueButton}
                    onClick={() => choose(option.view, option.destination)}>
                    Continue to {option.title}<ArrowRight aria-hidden="true" />
                  </button>
                </div>
              </article>
            );
          })}
      </section>
    </main>
  );
}

function CardTransition({ studio }: { studio: boolean }) {
  return <svg className={styles.transition} viewBox="0 0 800 150" preserveAspectRatio="none" aria-hidden="true">
    <path className={styles.wave} d={studio
      ? 'M0 65 C140 15 260 160 500 100 C640 65 665 -10 800 20 V150 H0 Z'
      : 'M0 35 C180 -30 265 145 515 115 C650 100 670 75 800 130 V150 H0 Z'} />
    <g className={styles.contours} fill="none">
      {studio ? <>
        <path d="M0 65 C140 15 260 160 500 100 C640 65 665 -10 800 20" />
        <path d="M460 130 C640 120 650 10 800 45" />
        <path d="M500 150 C655 150 660 35 800 70" />
        <path d="M580 150 C680 145 690 65 800 103" />
      </> : <>
        <path d="M0 60 C150 5 280 165 510 140 C650 125 675 100 800 153" />
        <path d="M0 35 C180 -30 265 145 515 115 C650 100 670 75 800 130" />
      </>}
    </g>
  </svg>;
}

