import { GuidanceScreenRegistration } from '../ai/GuidanceProvider';
import { StudioLoading } from '../shared/StudioLoading';
import { StudioActivityNavigation, StudioAdjacentActivities } from '../shared/StudioActivityNavigation';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { ArrowLeft, BookOpen, Check, ChevronDown, Maximize2, Minimize2, NotebookPen, Settings2, Timer } from 'lucide-react';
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
import { StudioReadingListening, type ReadingCompanion, type TutorConversationPanel } from './StudioReadingListening';
import type { ReadingRoomDraft } from './readingRoomMemory';
import { ReadingParagraphContext } from '@/pages/learner/video-watch/readingParagraphs';
import { ReadingTools } from '../lovable/ReadingTools';
import { embeddedReadingPdfs } from '@/pages/learner/video-watch/embeddedReadingPdf';
import { DocumentNotebooks } from './DocumentNotebooks';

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

function StudioReadingRoomContent({ kind, learnerId, componentId, title, navigation, resourceNavigation, relatedResources, companions = [], presentation, onBack, narratedAudio, listeningActivityOpen = false, tutorConversation, draftMemory }: {
  kind: LearnerKind; learnerId: string; componentId: string; title: string; navigation: StudioReadingNavigation;
  presentation?: 'reference'; onBack?: () => void;
  resourceNavigation?: ReactNode;
  narratedAudio?: ReactNode;
  listeningActivityOpen?: boolean;
  relatedResources?: ReactNode;
  companions?: ReadingCompanion[];
  tutorConversation?: TutorConversationPanel;
  draftMemory?: ReadingRoomDraft;
}) {
  const reference = presentation === 'reference';
  const ids = useId();
  const Heading = navigation.embedded ? 'h2' : 'h1';
  const { auth } = useAuth();
  const account = auth.account;
  const isOwner = Boolean(account && account.role === 'learner' && account.subjectType === 'learner'
    && String(account.subjectId) === learnerId);
  const [conversationActive, setConversationActive] = useState(false);
  const listeningOpen = listeningActivityOpen || conversationActive;
  const activity = useComponentActivityLifecycle({ kind, id: learnerId, componentId, readOnly: !isOwner, timingPaused: listeningOpen });
  const { component, completed, canProgress, onContentReady: onReady } = activity;
  const [passage, setPassage] = useState(draftMemory?.passage ?? '');
  const [passageAnchor, setPassageAnchor] = useState<ReadingNoteAnchor | undefined>(draftMemory?.passageAnchor);
  const selection = useRef({ passage, passageAnchor });
  selection.current = { passage, passageAnchor };
  useEffect(() => () => { if (draftMemory) Object.assign(draftMemory, selection.current); }, [draftMemory]);
  const [notebookOpen, setNotebookOpen] = useState(true);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(true);
  const [resourcesOpen, setResourcesOpen] = useState(false);
  const [focusMode, setFocusMode] = useState(reference);
  const readingRef = useRef<HTMLDivElement | null>(null);

  const preferences = useStudioReadingPreferences(componentId, isOwner);
  const documents = embeddedReadingPdfs(component?.contentHtml || '').documents;
  const multipleDocuments = documents.length > 1;
  const notebook = useReadingNotebook(kind, learnerId, componentId, isOwner && !multipleDocuments);
  useNoteHighlights(readingRef, notebook.notes, isOwner && !multipleDocuments && ['ready', 'saved', 'saving', 'save-error'].includes(notebook.status));

  const captureSelection = () => {
    const selected = captureNoteSelection(readingRef.current);
    if (!selected) return;
    setPassage(selected.passage);
    setPassageAnchor(selected.anchor);
    setNotebookOpen(true);
    if (reference) setToolsOpen(true);
  };

  const reveal = (panel: 'notebook' | 'settings') => {
    if (panel === 'notebook') setNotebookOpen(true);
    requestAnimationFrame(() => document.getElementById(`${ids}-${panel}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }));
  };

  const timingLabel = completed ? 'Reading complete'
    : listeningOpen ? 'Reading timer paused while the listening activity is open'
    : !canProgress ? 'Preview: reading time is not recorded'
    : !activity.componentAccess.open ? 'Reading time is recorded during working hours'
    : activity.expiredTiming ? 'Timing paused: restore your saved time below'
    : activity.phase !== 'consume' ? 'Timing paused while completing' : 'Counts while loaded and visible';

  const notebookPanel = multipleDocuments
    ? <DocumentNotebooks kind={kind} learnerId={learnerId} componentId={componentId} enabled={isOwner} root={readingRef} documents={documents} weekName={activity.weekLabel} memory={draftMemory} />
    : <ReadingNotebookPanel notebook={notebook} title={title} weekName={activity.weekLabel} passage={passage} passageAnchor={passageAnchor} onUseSelection={captureSelection} onClearPassage={() => { setPassage(''); setPassageAnchor(undefined); }} memory={draftMemory} />;

  const panels = <>
    <Panel id={`${ids}-notebook`} icon={<NotebookPen aria-hidden="true" />} title="My Notebook" open={notebookOpen} onToggle={() => setNotebookOpen(value => !value)}>
      {notebookPanel}
    </Panel>
    <Panel id={`${ids}-settings`} icon={<Settings2 aria-hidden="true" />} title="Reading settings" open={settingsOpen} onToggle={() => setSettingsOpen(value => !value)}>
      <ReadingSettingsPanel preferences={preferences.preferences} onChange={preferences.update} persisted={preferences.persisted} saveError={preferences.saveError} />
    </Panel>
    {relatedResources}
  </>;

  return (
    <div data-studio-tone="reading" data-reference-reading={reference || undefined} data-reading-focus={reference && focusMode || undefined} className={styles.room}>
      <StudioActivityNavigation navigation={navigation} />
      {reference ? <header className="studio-reading-heading">
        <GuidanceScreenRegistration workflow="reading" page="Reading Room" leave="reading-back" step={completed ? 'Reading completed' : activity.phase === 'consume' ? 'Read assigned material' : 'Reading completion'} priority={20}
          state={completed ? 'complete' : !canProgress ? 'readonly' : activity.loadError ? 'blocked' : 'available'} next={completed || activity.phase !== 'consume' ? 'reading-back' : 'reading-finish'}
          actions={[{ target: 'reading-finish', label: 'Finish reading', instruction: 'Read the assigned material. When ready, select Finish reading yourself and follow the existing completion form.' },
            { target: 'reading-back', label: 'Back to Week', instruction: 'Use Back to Week when you are ready to leave this reading. Any open completion form must be finished or closed using its own controls.' }]} />
        <button data-studio-guide="reading-back" onClick={onBack} aria-label="Back to Week" className="studio-reading-back"><ArrowLeft size={16} /><span>Back to Week</span></button>
        <div className="studio-reading-heading-title"><h1 id={`${ids}-title`} className="truncate text-sm font-semibold" title={title}>{title}</h1></div>
        <span className="studio-reading-clock text-xs text-muted-foreground" title={timingLabel}><Timer size={16} />{completed ? 'Recorded' : 'Reading time'} {completed ? formatRecordedClock(activity.completedTime) ?? 'Not recorded' : formatClock(activity.elapsedSeconds)}</span>
        <div className="studio-reading-actions">
          {resourceNavigation && <button aria-label="Reading resources" className="studio-reading-resources-toggle" onClick={() => { setToolsOpen(false); setResourcesOpen(true); }}><BookOpen size={17} /><span>Resources</span></button>}
          <button aria-label="Reading settings and notebook" className="studio-reading-tools-toggle" onClick={() => { setResourcesOpen(false); setNotebookOpen(true); setToolsOpen(true); reveal('notebook'); }}><NotebookPen size={17} /><span>My Notebook</span></button>
          <button aria-label={focusMode ? 'Exit focus mode' : 'Enter focus mode'} aria-pressed={focusMode} onClick={() => { setResourcesOpen(false); setToolsOpen(false); setFocusMode(value => !value); }}>{focusMode ? <Minimize2 size={17} /> : <Maximize2 size={17} />}<span>{focusMode ? 'Exit focus' : 'Focus'}</span></button>
        </div>
      </header> : resourceNavigation}

      {!navigation.embedded && <div className={styles.compactControls} aria-label="Reading tools">
        <button type="button" onClick={() => reveal('notebook')}><NotebookPen aria-hidden="true" />Notebook</button>
        <button type="button" onClick={() => reveal('settings')}><Settings2 aria-hidden="true" />Settings</button>
      </div>}

      {navigation.embedded && !reference && <div role="group" aria-label="Reading tools" className="mb-4 flex flex-wrap items-center gap-3 rounded-xl border border-[var(--studio-border)] bg-[var(--studio-surface)] px-4 py-3">
        <Heading id={`${ids}-title`} className="mr-auto text-sm font-semibold">{title}</Heading>
        <span className="inline-flex items-center gap-2 text-xs text-[var(--studio-text-muted)]" title={timingLabel}><Timer size={15} aria-hidden="true" />{completed ? 'Recorded' : 'Reading time'} <strong className="tabular-nums">{completed ? formatRecordedClock(activity.completedTime) ?? 'Not recorded' : formatClock(activity.elapsedSeconds)}</strong></span>
        <button type="button" aria-expanded={notebookOpen} aria-controls={`${ids}-notebook`} onClick={() => reveal('notebook')} className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-[var(--studio-accent-surface)] px-3 text-sm font-semibold"><NotebookPen size={16} aria-hidden="true" />My Notebook</button>
      </div>}

      <div className={reference ? "studio-reading-layout" : navigation.embedded ? 'grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_19rem]' : styles.layout}>
        {reference && resourceNavigation && <ReadingTools resources forceDrawer open={resourcesOpen} onClose={() => setResourcesOpen(false)}>{resourceNavigation}</ReadingTools>}
        <article className={`${styles.readingCard} ${reference ? "studio-reading-paper" : ""} ${navigation.embedded ? '!shadow-none' : ''}`} aria-labelledby={`${ids}-title`}>
          {narratedAudio}
          {listeningOpen && !completed && <p role="status" className="studio-reading-paused">{reference ? 'Reading timer paused while listening is open. Switch to Device read-aloud to resume reading.' : 'Reading timer paused while listening is open. Close the player to resume.'}</p>}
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

          <div ref={readingRef} className={`${styles.readingBody} ${reference ? 'studio-reading-body' : navigation.embedded ? '!max-w-none !p-4 sm:!p-5' : ''}`} hidden={activity.phase === 'reflect'}>
            {activity.loading && <StudioLoading label="Loading the reading…" />}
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
                renderListening={controls => activity.phase === 'consume' ? reference
                  ? <div className="studio-reading-listen"><StudioReadingListening collapsible kind={kind} learnerId={learnerId} controls={controls} companions={companions}
                    conversation={tutorConversation && { ...tutorConversation, onActiveChange: setConversationActive }} /></div>
                  : <StudioReadingListening kind={kind} learnerId={learnerId} controls={controls} companions={companions} /> : null} />
              </ReadingParagraphContext.Provider>
            )}
          </div>

          <footer className={styles.readingFooter}>
            {completed ? (
              <p className={styles.panelHint}>This reading is complete. Your recorded time and reflection are kept in your learning record.</p>
            ) : component && canProgress ? (
              <button type="button" className={styles.primaryLink}
                disabled={activity.finishDisabled || !activity.openable || activity.loading || activity.submitting || activity.phase !== 'consume'}
                data-studio-guide="reading-finish" onClick={activity.finishConsuming}>Finish reading <Check aria-hidden="true" /></button>
            ) : null}

          </footer>
        </article>

        {reference ? <ReadingTools forceDrawer={focusMode} open={toolsOpen} onClose={() => setToolsOpen(false)}>{panels}</ReadingTools> : <aside className={styles.sidePanels} aria-label="Notebook and reading settings">
          {relatedResources && <div className="min-w-0 min-[721px]:col-span-2 min-[1181px]:col-span-1">{relatedResources}</div>}
          <Panel id={`${ids}-notebook`} icon={<NotebookPen aria-hidden="true" />} title={navigation.embedded ? 'My Notebook' : 'Reading notebook'}
            toolbarControlled={navigation.embedded} open={notebookOpen} onToggle={() => setNotebookOpen(open => !open)}>
            {notebookPanel}
          </Panel>
          <Panel id={`${ids}-settings`} icon={<Settings2 aria-hidden="true" />} title="Reading settings"
            open>
            <ReadingSettingsPanel preferences={preferences.preferences} onChange={preferences.update}
              persisted={preferences.persisted} saveError={preferences.saveError} />
          </Panel>
        </aside>}
      </div>

      <div className={styles.completionDialogs}><ActivityCompletionDialogs activity={activity} /></div>
      <StudioAdjacentActivities navigation={navigation} />
    </div>
  );
}
