import { ArrowRight, BookMarked, BookOpen, FileText, GraduationCap, Layers, LayoutGrid, Library, NotebookPen, PenLine, Play, Sparkles, Target } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { rememberLearningViewSelection, type LearningView } from './session';
import styles from './learningView.module.css';

const options: Array<{
  view: LearningView;
  title: string;
  description: string;
  destination: string;
  icon: typeof LayoutGrid;
}> = [
  {
    view: 'tab',
    title: 'Tab View',
    description: 'Continue with the familiar learner portal and its existing navigation.',
    destination: '/learner/home',
    icon: LayoutGrid,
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
      <header className={styles.intro}>
        <img className={styles.logo} src="/assets/kbc-logo.png" alt="Kent Business College" />
        <p className={styles.eyebrow}>Learner portal</p>
        <h1 id="learning-view-title">How would you like to <em>learn</em> today?</h1>
        <p className={styles.subtitle}>Choose a view for this sign-in session. You can switch again<br className="hidden sm:block" /> at any time.</p>
      </header>
      <section className={styles.options} aria-labelledby="learning-view-title">
          {options.map(option => {
            const Icon = option.icon;
            const studio = option.view === 'studio';
            return (
              <div key={option.view} className={`${styles.scene} ${studio ? styles.studioScene : styles.tabScene}`}>
                <SceneDecoration studio={studio} />
                <article className={styles.card} aria-labelledby={`${option.view}-view-title`}>
                  <div className="flex items-start justify-between gap-4">
                    <span className={styles.icon}><Icon aria-hidden="true" /></span>
                    <span className={styles.badge}>{studio ? 'New · Focused experience' : 'Classic experience'}</span>
                  </div>
                  <h2 id={`${option.view}-view-title`}>{studio ? <>Studio <em>View</em></> : option.title}</h2>
                  <p className={styles.description}>{option.description}</p>
                  {studio ? <ul className={styles.pillList} aria-label="Studio experience">
                    <li>Focus</li><li>Create</li><li>Reflect</li>
                  </ul> : <ul className={styles.featureList} aria-label="Tab View experience">
                    <li>Courses</li><li>Assignments</li><li>Grades</li>
                  </ul>}
                  <button type="button" className={styles.continueButton}
                    onClick={() => choose(option.view, option.destination)}>
                    Continue to {option.title}<ArrowRight aria-hidden="true" />
                  </button>
                </article>
              </div>
            );
          })}
      </section>
    </main>
  );
}

function SceneDecoration({ studio }: { studio: boolean }) {
  return <div className={styles.decoration} aria-hidden="true">
    <span className={styles.orbit} />
    {studio ? <>
      <span className={styles.tools}><Layers /><Target /></span>
      <span className={styles.focusBadge}><Play />Focused learning</span>
      <span className={styles.journeyBadge}><span className={styles.journeyLine} />Your learning journey</span>
    </> : <>
      <BookOpen className={styles.bookDoodle} /><FileText className={styles.fileDoodle} />
      <GraduationCap className={styles.capDoodle} /><PenLine className={styles.penDoodle} />
      <BookMarked className={styles.bookmarkDoodle} /><Library className={styles.libraryDoodle} />
      <NotebookPen className={styles.notebookDoodle} />
    </>}
  </div>;
}

