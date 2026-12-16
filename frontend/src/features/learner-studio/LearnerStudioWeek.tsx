import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowDown, ArrowRight, ArrowUpRight, BookOpen, Check, ChevronDown, Clock3, Headphones, Maximize2, Play, Sparkles } from 'lucide-react';
import type { StudioActivity, StudioPoint, StudioWeek } from './studioModel';
import { formatPreviewTime, publicAssetUrl } from './studioModel';
import styles from './LearnerStudioWeek.module.css';
import { LiveSessionLearningStatus } from '@/components/feature/LiveSessionLearningStatus';

interface Props {
  week: StudioWeek;
  mode?: 'preview' | 'learner' | 'author-preview';
  onRead?: (point: StudioPoint) => void;
  onInspectActivity?: (id: string) => void;
  onReturn?: () => void;
  liveSession?: ReactNode;
  groupingError?: string | null;
  previewSeconds?: number;
  reflectionDraft?: string;
  onReflectionChange?: (value: string) => void;
}

const typeLabel = (value: string) => ({ reading: 'Reading', video: 'Video lesson', podcast: 'Listen', audio: 'Listen',
  powerpoint: 'Slide deck', reflection: 'Reflection', assignment: 'Assignment', quiz: 'Knowledge check',
  live_session: 'Live session', 'live-session': 'Live session', recording: 'Recording',
  'monthly-ksb-quiz': 'Monthly KSB quiz', workplace_evidence: 'Workplace evidence',
}[value] || value.replace(/[-_]/g, ' '));

function MediaCard({ item }: { item: NonNullable<StudioPoint['media']>[number] }) {
  const [expanded, setExpanded] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const source = publicAssetUrl(item.url);
  let embed: string | null = null;
  if (source) {
    const parsed = new URL(source);
    if (['www.youtube-nocookie.com', 'www.youtube.com', 'iframe.mediadelivery.net', 'player.vimeo.com'].includes(parsed.hostname)
      && /^\/(embed|play|video)\//.test(parsed.pathname)) embed = source;
  }
  return <article className={`${styles.mediaCard} ${expanded ? styles.expandedMedia : ''}`}>
    <div className={styles.mediaPoster}>
      {loaded && embed ? <iframe src={embed} title={item.title} allow="accelerometer; encrypted-media; gyroscope; picture-in-picture; fullscreen" allowFullScreen />
        : <button type="button" onClick={() => setLoaded(true)} disabled={!embed} aria-label={`Play ${item.title}`}>
          <span className={styles.mediaPlay}><Play size={24} fill="currentColor" /></span>
          <span>{embed ? 'Watch this lesson' : 'Media preview unavailable'}</span>
        </button>}
    </div>
    <div className={styles.mediaCopy}><span className={styles.label}>{item.label}</span><h4>{item.title}</h4>
      <p>Explore the idea at your own pace.</p>
      <button type="button" onClick={() => setExpanded(value => !value)} aria-expanded={expanded}><Maximize2 size={14} /> {expanded ? 'Restore player' : 'Expand player'}</button>
    </div>
  </article>;
}

function ActivityCard({ activity, onInspect }: { activity: StudioActivity; onInspect?: (id: string) => void }) {
  return <article className={styles.activityCard} data-activity-id={activity.id}>
    <div><span className={styles.label}>{typeLabel(activity.type)}</span><h4>{activity.title}</h4>
      <div className={styles.activityMeta}><span><Clock3 size={13} />{activity.timeLabel}</span>
        {activity.status && <span className={activity.status === 'completed' ? styles.completed : ''}>{activity.status === 'completed' && <Check size={13} />}{activity.status.replace(/-/g, ' ')}</span>}
        {activity.actualHours != null && <span>{activity.actualHours.toLocaleString(undefined, { maximumFractionDigits: 2 })} recorded hours</span>}
      </div>
      {!!activity.ksbCodes?.length && <div className={styles.badges} aria-label="Mapped KSB learning links">{activity.ksbCodes.map(code => <span key={code}>{code}</span>)}</div>}
      {activity.reflectionKsbs?.filter(selection => selection.codes.length).map(selection => <div key={selection.status} className={styles.badges} aria-label={`Reflection KSBs: ${selection.status}`}><small>Your reflection · {selection.status.replace(/_/g, ' ')}</small>{selection.codes.map(code => <span key={code}>{code}</span>)}</div>)}
      {!!activity.recordedKsbCodes?.length && <div className={styles.badges} aria-label="Recorded KSBs"><small>Recorded for you</small>{activity.recordedKsbCodes.map(code => <span key={code}>{code}</span>)}</div>}
      {activity.liveSessionLearning && <LiveSessionLearningStatus learning={activity.liveSessionLearning} />}
    </div>
    {onInspect ? <button type="button" className={styles.textAction} onClick={() => onInspect(activity.id)}>Preview activity <ArrowUpRight size={15} /></button>
      : activity.href ? <Link className={styles.textAction} to={activity.href}>{activity.status === 'completed' ? 'Review' : activity.status === 'in-progress' ? 'Continue' : 'Open activity'} <ArrowUpRight size={15} /></Link>
        : <span className={styles.quiet}>Activity unavailable in this view</span>}
  </article>;
}

function PointActivities({ point, onInspect }: { point: StudioPoint; onInspect?: (id: string) => void }) {
  const [chosen, setChosen] = useState(point.activities.find(activity => activity.status !== 'completed')?.id || point.activities[0]?.id || '');
  if (point.activities.length <= 6) return <div className={styles.activityList}>{point.activities.map(activity => <ActivityCard key={activity.id} activity={activity} onInspect={onInspect} />)}</div>;
  const selected = point.activities.find(activity => activity.id === chosen) || point.activities[0];
  const index = point.activities.indexOf(selected);
  return <div className={styles.activityList}>
    <div className={styles.activityPicker}><label>Choose one activity<select aria-label={`${point.title} activity`} value={selected.id} onChange={event => setChosen(event.target.value)}>{point.activities.map((activity, position) => <option key={activity.id} value={activity.id}>{position + 1}. {typeLabel(activity.type)} · {activity.title}{activity.status === 'completed' ? ' ✓' : ''}</option>)}</select></label>
      <nav aria-label={`${point.title} activity selection`}><button type="button" disabled={index === 0} onClick={() => setChosen(point.activities[index - 1].id)}>← Previous</button><span>Activity {index + 1} of {point.activities.length}</span><button type="button" disabled={index === point.activities.length - 1} onClick={() => setChosen(point.activities[index + 1].id)}>Next →</button></nav>
    </div><ActivityCard activity={selected} onInspect={onInspect} />
  </div>;
}

/** One presentation; activity access, completion, time and submissions remain owned by the LMS. */
export function LearnerStudioWeek({ week, mode = 'preview', onRead, onInspectActivity, onReturn, liveSession, groupingError, previewSeconds = 0, reflectionDraft, onReflectionChange }: Props) {
  const [active, setActive] = useState('start');
  const [localReflection, setLocalReflection] = useState('');
  const reflection = reflectionDraft ?? localReflection;
  const setReflection = onReflectionChange || setLocalReflection;
  const [draftKept, setDraftKept] = useState(false);
  const isPreview = mode !== 'learner';
  return <div className={styles.studioRoot}>
    <header className={styles.brandBar}>
      <a className={styles.brand} href="#studio-start"><img src="/studio-preview/kbc-crest.png" alt="Kent Business College crest" width="46" height="54" /><span>Kent Business College<small>PROJECT CONTROLS &amp; MANAGEMENT</small></span></a>
      <div className={styles.headerActions}>{isPreview && <span className={styles.previewPill}>Learner preview</span>}
        {onReturn && <button type="button" onClick={onReturn}>Return to current view <ArrowUpRight size={14} /></button>}
      </div>
    </header>
    {isPreview && <div className={styles.previewNotice}>Preview experience. Your learning record, hours, assessments and certificates are not changed.</div>}
    <section className={styles.hero} id="studio-start">
      <div className={styles.heroInner}>
        <div className={styles.heroCopy}>
          <div className={styles.breadcrumb}>Your learning <span>/</span> The Studio <span>/</span> {week.weekLabel}</div>
          <p className={styles.eyebrow}><span /> {week.weekLabel} · A little, often</p>
          <h1>{week.title.includes(':') ? <>{week.title.split(':')[0]}<em>{week.title.split(':').slice(1).join(':').trim()}</em></> : week.title}</h1>
          <p className={styles.heroSubtitle}>{week.subtitle}</p>
          <p className={styles.heroDescription}>Read. Watch. Listen. Make it your own. A thoughtful route through this week's learning.</p>
          <a className={styles.goldButton} href="#studio-content" onClick={() => setActive('start')}>Step into this week <ArrowDown size={17} /></a>
          <div className={styles.heroFacts}><span><BookOpen size={15} />{week.points.length} learning {week.points.length === 1 ? 'section' : 'sections'}</span><span><Headphones size={15} />Choose a comfortable way to learn</span></div>
        </div>
        {week.sourceUrl ? <figure className={styles.heroArt}><img src="/studio-preview/week01-first-horizon.png" alt="The First Horizon: a sunlit path with gold and teal artwork" /><figcaption>THE TRANSFORMATION STUDIO <span>One idea. A useful next step.</span></figcaption></figure>
          : <div className={`${styles.heroArt} ${styles.brandArt}`} aria-hidden="true"><span>{week.weekLabel}</span><BookOpen size={76} strokeWidth={.8} /><p>A wider<br /><em>perspective.</em></p></div>}
      </div>
    </section>
    <div className={styles.formatStrip}><span>ONE WEEK. DIFFERENT WAYS TO LEARN.</span><span>Read <i /> Watch <i /> Listen <i /> Reflect <i /> Apply</span></div>
    <main className={styles.learningLayout} id="studio-content">
      <aside className={styles.sidebar}>
        <p className={styles.eyebrow}>YOUR ROUTE THROUGH {week.weekLabel.toUpperCase()}</p><h2>Make it your own.</h2>
        <nav aria-label="This week's learning"><a href="#studio-intro" aria-current={active === 'start' ? 'location' : undefined} onClick={() => setActive('start')}>Start here <ArrowRight size={13} /></a>
          {!!week.introMedia?.length && <a href="#studio-listen" onClick={() => setActive('listen')}>The song &amp; podcast</a>}
          {week.points.map((point, index) => <a key={point.id} href={`#studio-point-${index + 1}`} aria-current={active === point.id ? 'location' : undefined} onClick={() => setActive(point.id)}><span>{String(index + 1).padStart(2, '0')}</span>{point.title}</a>)}
          <a href="#studio-reflect" onClick={() => setActive('reflect')}>Reflect &amp; connect your KSBs</a><a href="#studio-record" onClick={() => setActive('record')}>Your learning record</a>
        </nav>
        <div className={styles.sidebarNote}><Sparkles size={19} /><h3>A little, often.</h3><p>Choose one activity, give it your attention, then take a break. Return to the next idea when you're ready.</p></div>
      </aside>
      <div className={styles.learningColumn}>
        <section className={styles.introduction} id="studio-intro"><p className={styles.eyebrow}>BEGIN WITH A BETTER QUESTION</p><h2>A new perspective starts here.</h2>{week.intro.map((paragraph, index) => <p key={index}>{paragraph}</p>)}</section>
        {!!week.introMedia?.length && <section id="studio-listen" className={styles.pointSection}><p className={styles.eyebrow}>ANOTHER WAY INTO THE IDEAS</p><h2>The song &amp; podcast</h2><p className={styles.quiet}>Listen to the bigger picture, then explore the ideas one at a time.</p><div className={styles.mediaGrid}>{week.introMedia.map(item => <MediaCard key={item.title} item={item} />)}</div></section>}
        {liveSession && <section className={styles.liveSession}>{liveSession}</section>}
        {groupingError && <p role="status" className={styles.warning}>Learning sections could not load. All available activities are still shown below. {groupingError}</p>}
        {week.points.map((point, index) => <section key={point.id} className={styles.pointSection} id={`studio-point-${index + 1}`}>
          <header className={styles.pointHeading}><span className={styles.pointNumber}>{String(index + 1).padStart(2, '0')}</span><div><p className={styles.eyebrow}>EXPLORE · CONNECT · APPLY</p><h2>{point.title}</h2><p>{point.subtitle}</p></div></header>
          {point.sections.map(section => <article key={section.id} className={styles.lessonText}><h3>{section.title}</h3><p className={styles.standfirst}>{section.standfirst}</p>{section.paragraphs.map((paragraph, at) => <p key={at}>{paragraph}</p>)}
            <div className={styles.takeaway}><span>KEEP THIS THOUGHT</span><p>{section.takeaway}</p></div>
            <details className={styles.reflectPrompt}><summary><span>Pause &amp; reflect</span>{section.reflection}<ChevronDown size={14} /></summary><p>Keep this question in mind as you read. Use your reflection space below to make a useful connection to your work.</p></details>
          </article>)}
          {!!point.media?.length && <><p className={styles.eyebrow}>WATCH THE IDEA TAKE SHAPE</p><div className={styles.mediaGrid}>{point.media.map((item, at) => <MediaCard key={`${item.title}-${at}`} item={item} />)}</div></>}
          {point.reading && onRead && <div className={styles.readingInvitation}><span className={styles.readingIcon}><BookOpen size={28} strokeWidth={1.3} /></span><div><p className={styles.eyebrow}>READ IT. MAKE IT YOURS.</p><h3>Your reading room</h3><p>Explore the book extract and extended reading. Adjust the page, listen aloud, highlight an idea and keep a note.</p><small>Text &amp; original PDF · Comfortable reading controls · Your notebook</small></div><button type="button" onClick={() => onRead(point)}>Open reading room <ArrowUpRight size={17} /></button></div>}
          {!!point.activities.length && <PointActivities point={point} onInspect={onInspectActivity} />}
        </section>)}
        {!week.points.length && <p className={styles.warning}>No activities are available for this week yet.</p>}
        <section className={styles.reflectionSection} id="studio-reflect"><p className={styles.eyebrow}>MAKE THE LEARNING YOURS</p><h2>One insight. One useful next step.</h2><p>Explain an idea in your own words. Connect it to your work, decide what evidence matters, and identify your next practical action.</p>
          {mode === 'preview' && <><label className={styles.fieldLabel} htmlFor="studio-reflection">Your reflection · preview draft</label><textarea id="studio-reflection" value={reflection} maxLength={3000} onChange={event => { setReflection(event.target.value); setDraftKept(false); }} placeholder="What changed your thinking? How could you apply it?" /><button type="button" className={styles.primaryButton} onClick={() => setDraftKept(true)} disabled={!reflection.trim()}>Keep in this preview <Check size={15} /></button>{draftKept && <p role="status" className={styles.quiet}>Draft kept while this preview is open. It has not been submitted.</p>}</>}
          {!!week.ksbs.length && <div className={styles.ksbSection}><h3>Connections to your professional learning</h3><p>These are learning links. Your existing evidence and assessment rules still apply.</p>{week.ksbs.map(ksb => <details key={ksb.code}><summary><span>{ksb.code}</span>{ksb.description}<span className={styles.plus}>+</span></summary><p>{ksb.reflection}</p></details>)}</div>}
        </section>
        <section className={styles.recordPanel} id="studio-record"><p className={styles.eyebrow}>YOUR LEARNING, MADE VISIBLE</p><h2>Your {week.weekLabel.toLowerCase()} learning record</h2>
          {week.summary ? <><div className={styles.recordMetrics}><div><strong>{week.summary.progress}%</strong><span>{week.summary.completed} of {week.summary.total} activities complete</span></div><div><strong>{week.summary.actualHours == null ? 'Unavailable' : week.summary.actualHours.toLocaleString(undefined, { maximumFractionDigits: 2 })}</strong><span>Recorded learning hours</span></div><div><strong>{week.summary.plannedHours.toLocaleString(undefined, { maximumFractionDigits: 2 })}</strong><span>Planned learning hours</span></div></div><p>These values come from your existing learning record. Open an activity to continue with its normal time, reflection and submission workflow.</p></>
            : <><div className={styles.recordMetrics}><div><strong>{formatPreviewTime(previewSeconds)}</strong><span>Reading practice in this preview</span></div><div><strong>Preview only</strong><span>No learner record connected</span></div></div><p>Preview time and drafts are not credited as learning, attendance or completed KSBs. Your current LMS record is unchanged.</p></>}
        </section>
        <footer className={styles.weekFooter}><p className={styles.eyebrow}>TAKE THE NEXT STEP</p><h2>Bring a better question to work.</h2><p>Choose one insight. Try one useful action. Return and reflect on what changed.</p>{week.sourceUrl && <a href={week.sourceUrl} target="_blank" rel="noreferrer">Explore the original Week 1 <ArrowUpRight size={15} /></a>}</footer>
      </div>
    </main>
    <footer className={styles.brandFooter}><span>KENT BUSINESS COLLEGE</span><span>Professional learning. Lasting impact.</span></footer>
  </div>;
}
