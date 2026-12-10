import { StudioActivityNavigation, StudioAdjacentActivities } from '../shared/StudioActivityNavigation';
import { useId, useRef, useState, type ReactNode } from 'react';
import { BookOpen, Check, ChevronDown, NotebookPen, Settings2, Timer } from 'lucide-react';
import { useComponentActivityLifecycle } from '@/pages/learner/video-watch/useComponentActivityLifecycle';
import { type LearnerKind } from '@/api/learnerDetail';
import type { ReadingNoteAnchor } from '@/api/readingWorkspaces';
import { formatClock, formatRecordedClock } from '@/components/feature/ReflectionWindow.helpers';
import { useAuth } from '@/hooks/useAuth';
import { AccessibleReadingMaterial, ActivityCompletionDialogs, ActivityReflection } from '@/pages/learner/video-watch/page';
import { ReadingNotebookPanel } from './ReadingNotebookPanel';
import { ReadingSettingsPanel } from './ReadingSettingsPanel';
import { useReadingNotebook } from './useReadingNotebook';
import { useStudioReadingPreferences } from './useStudioReadingPreferences';
import styles from './studioReading.module.css';
import { captureNoteSelection, useNoteHighlights } from './noteHighlights';
import { StudioReadingListening } from './StudioReadingListening';
import { ReadingParagraphContext } from '@/pages/learner/video-watch/readingParagraphs';

import type { StudioActivityNavigationData } from '../shared/StudioActivityNavigation';
export type StudioReadingNavigation = StudioActivityNavigationData;

function Panel({ id, icon, title, open, onToggle, children, toolbarControlled = false }: {
  id: string; icon: ReactNode; title: string; open: boolean; onToggle?: () => void; children: ReactNode; toolbarControlled?: boolean;
}) {
  return (
    <section className={styles.panel} id={id} aria-labelledby={`${id}-title`} hidden={toolbarControlled && !open}>
      <h2 id={`${id}-title`} className={styles.panelTitle}>
        {toolbarControlled || !onToggle ? <span className="flex items-center gap-2 px-4 py-4 text-base font-semibold">{icon}{title}</span> : <button type="button" aria-expanded={open} aria-controls={`${id}-body`} onClick={onToggle}>
          {icon}<span>{title}</span><ChevronDown aria-hidden="true" data-open={open} />
        </button>}
      </h2>
      <div id={`${id}-body`} hidden={!open} className={styles.panelBody}>{children}</div>
    </section>
  );
}

/** Studio presentation of the canonical activity lifecycle and reading renderer. */
export function StudioReadingRoom(props: Parameters<typeof StudioReadingRoomContent>[0]) {
  const { auth } = useAuth();
  return <StudioReadingRoomContent key={`${auth.account?.id ?? 'preview'}:${props.kind}:${props.learnerId}:${props.componentId}`} {...props} />;
}

function StudioReadingRoomContent({ kind, learnerId, componentId, title, navigation, resourceNavigation, relatedResources, companions = [] }: {
  kind: LearnerKind; learnerId: string; componentId: string; title: string; navigation: StudioReadingNavigation;
  resourceNavigation?: ReactNode;
  relatedResources?: ReactNode;
  companions?: { id: string; title: string; expectedHours?: number | null }[];
}) {
  const ids = useId();
  const Heading = navigation.embedded ? 'h2' : 'h1';
  const { auth } = useAuth();
  const account = auth.account;
  const isOwner = Boolean(account && account.role === 'learner' && account.subjectType === 'learner'
    && String(account.subjectId) === learnerId);
  const activity = useComponentActivityLifecycle({ kind, id: learnerId, componentId, readOnly: !isOwner });
  const { component, completed, canProgress, onContentReady: onReady } = activity;
  const [passage, setPassage] = useState('');
  const [passageAnchor, setPassageAnchor] = useState<ReadingNoteAnchor>();
  const [notebookOpen, setNotebookOpen] = useState(true);
  const readingRef = useRef<HTMLDivElement | null>(null);

  const preferences = useStudioReadingPreferences(componentId, isOwner);
  const notebook = useReadingNotebook(kind, learnerId, componentId, isOwner);
  useNoteHighlights(readingRef, notebook.notes, isOwner && ['ready', 'saved', 'saving', 'save-error'].includes(notebook.status));

  const captureSelection = () => {
    const selected = captureNoteSelection(readingRef.current);
    if (!selected) return;
    setPassage(selected.passage);
    setPassageAnchor(selected.anchor);
    setNotebookOpen(true);
  };

  const reveal = (panel: 'notebook' | 'settings') => {
    if (panel === 'notebook') setNotebookOpen(true);
    requestAnimationFrame(() => document.getElementById(`${ids}-${panel}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }));
  };

  const timingLabel = completed ? 'Reading complete'
    : !canProgress ? 'Preview: reading time is not recorded'
    : !activity.componentAccess.open ? 'Reading time is recorded during working hours'
    : activity.expiredTiming ? 'Timing paused: restore your saved time below'
    : activity.phase !== 'consume' ? 'Timing paused while completing' : 'Counts while loaded and visible';

  return (
    <div data-studio-tone="reading" className={styles.room}>
      <StudioActivityNavigation navigation={navigation} />
      {resourceNavigation}

      {!navigation.embedded && <div className={styles.compactControls} aria-label="Reading tools">
        <button type="button" onClick={() => reveal('notebook')}><NotebookPen aria-hidden="true" />Notebook</button>
        <button type="button" onClick={() => reveal('settings')}><Settings2 aria-hidden="true" />Settings</button>
      </div>}

      {navigation.embedded && <div role="group" aria-label="Reading tools" className="mb-4 flex flex-wrap items-center gap-3 rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] px-4 py-3">
        <Heading id={`${ids}-title`} className="mr-auto text-sm font-semibold">{title}</Heading>
        <span className="inline-flex items-center gap-2 text-xs text-[var(--studio-text-muted)]" title={timingLabel}><Timer size={15} aria-hidden="true" />{completed ? 'Recorded' : 'Reading time'} <strong className="tabular-nums">{completed ? formatRecordedClock(activity.completedTime) ?? 'Not recorded' : formatClock(activity.elapsedSeconds)}</strong></span>
        <button type="button" aria-expanded={notebookOpen} aria-controls={`${ids}-notebook`} onClick={() => reveal('notebook')} className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-[var(--studio-accent-surface)] px-3 text-sm font-semibold"><NotebookPen size={16} aria-hidden="true" />My Notebook</button>
      </div>}

      <div className={navigation.embedded ? 'grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_19rem]' : styles.layout}>
        <article className={`${styles.readingCard} ${navigation.embedded ? '!shadow-none' : ''}`} aria-labelledby={`${ids}-title`}>
          {!navigation.embedded && <header className={styles.readingHeader}>
            <span className={styles.readingIcon} aria-hidden="true"><BookOpen /></span>
            <div>
              <p className={styles.eyebrow}>{navigation.eyebrow}</p>
              <Heading id={`${ids}-title`}>{title}</Heading>
            </div>
            {completed && <span className={styles.completed}><Check aria-hidden="true" />Completed</span>}
          </header>}
          {!navigation.embedded && <div className={styles.timerBar} aria-live="polite">
            <Timer aria-hidden="true" />
            <span><small>{completed ? 'Recorded time' : 'Reading time'}</small><strong>{completed
              ? formatRecordedClock(activity.completedTime) ?? 'Not recorded'
              : formatClock(activity.elapsedSeconds)}</strong></span>
            <span className={styles.timerState}>{timingLabel}</span>
          </div>}
          {activity.expiredTiming && <div role="alert" className={styles.notice}>
            <p>Your time needs to sync before you finish. Your previous time and answers are kept.</p>
            <button type="button" className={styles.outlineButton} disabled={activity.recoveringTiming} onClick={activity.restartTiming}>
              {activity.recoveringTiming ? 'Restoring...' : 'Restore saved time'}
            </button>
          </div>}
          {[activity.submitError, activity.timingSyncError, activity.refreshError].filter(Boolean).map((error, index) => (
            <p key={index} className={styles.inlineError} role="alert">{error}</p>
          ))}
          {[activity.timingNotice, activity.rewardNotice].filter(Boolean).map((notice, index) => <p key={index} role="status">{notice}</p>)}
          {activity.phase === 'reflect' && <ActivityReflection activity={activity} />}

          <div ref={readingRef} className={`${styles.readingBody} ${navigation.embedded ? '!max-w-none !p-4 sm:!p-5' : ''}`} hidden={activity.phase === 'reflect'}>
            {activity.loading && <p role="status" className={styles.panelLead}>Loading the reading…</p>}
            {activity.loadError && (
              <div className={styles.notice} role="alert">
                <p>{activity.loadError}</p>
                <button type="button" className={styles.outlineButton} onClick={() => activity.setLoadRevision(value => value + 1)}>Try again</button>
              </div>
            )}
            {!activity.loading && !activity.loadError && !component && <p className={styles.panelLead}>This reading is not available in your plan.</p>}
            {component && (
              <ReadingParagraphContext.Provider value>
              <AccessibleReadingMaterial component={component} title={title} onReady={onReady}
                preferences={preferences.preferences} showToolbar={false} supplementaryText={navigation.embedded}
                renderListening={controls => activity.phase === 'consume' ? <StudioReadingListening kind={kind} learnerId={learnerId} controls={controls} companions={companions} /> : null} />
              </ReadingParagraphContext.Provider>
            )}
          </div>

          <footer className={styles.readingFooter}>
            {completed ? (
              <p className={styles.panelHint}>This reading is complete. Your recorded time and reflection are kept in your learning record.</p>
            ) : component && canProgress ? (
              <button type="button" className={styles.primaryLink}
                disabled={activity.finishDisabled || !activity.openable || activity.loading || activity.submitting || activity.phase !== 'consume'}
                onClick={activity.finishConsuming}>Finish reading <Check aria-hidden="true" /></button>
            ) : null}

          </footer>
        </article>

        <aside className={styles.sidePanels} aria-label="Notebook and reading settings">
          {relatedResources && <div className="min-w-0 min-[721px]:col-span-2 min-[1181px]:col-span-1">{relatedResources}</div>}
          <Panel id={`${ids}-notebook`} icon={<NotebookPen aria-hidden="true" />} title={navigation.embedded ? 'My Notebook' : 'Reading notebook'}
            toolbarControlled={navigation.embedded} open={notebookOpen} onToggle={() => setNotebookOpen(open => !open)}>
            <ReadingNotebookPanel notebook={notebook} title={title} passage={passage} passageAnchor={passageAnchor}
              onUseSelection={captureSelection} onClearPassage={() => { setPassage(''); setPassageAnchor(undefined); }} />
          </Panel>
          <Panel id={`${ids}-settings`} icon={<Settings2 aria-hidden="true" />} title="Reading settings"
            open>
            <ReadingSettingsPanel preferences={preferences.preferences} onChange={preferences.update}
              persisted={preferences.persisted} saveError={preferences.saveError} />
          </Panel>
        </aside>
      </div>

      <div className={styles.completionDialogs}><ActivityCompletionDialogs activity={activity} /></div>
      <StudioAdjacentActivities navigation={navigation} />
    </div>
  );
}
