import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { X, FileText, PlayCircle, CheckCircle2 } from 'lucide-react';
import { AssessmentForm } from './AssessmentForm';
import type { HumanAnswer } from './contracts';
import { calls, dateLabel, plans, responses, reviewers, rubrics, sessions, teaching, teachingDefinition, tickets } from './previewData';
import { Badge, DataTable, Panel, Progress } from './ui';
import { useHubQuery } from './location';
import styles from './QualityHub.module.css';

export function RecordDetail({ id, readOnly }: { id: string; readOnly: boolean }) {
  const { params, update, href } = useHubQuery();
  const dialog = useRef<HTMLDialogElement>(null);
  const [drafts, setDrafts] = useState<Record<string, Record<string, HumanAnswer>>>({});
  const [note, setNote] = useState('');
  const session = sessions.find(row => row.id === id);
  const call = calls.find(row => row.id === id);
  const response = responses.find(row => row.id === id);
  const lesson = teaching.find(row => row.id === id);
  const ticket = tickets.find(row => row.id === id);
  const plan = plans.find(row => row.id === id);
  const newKind = ({ 'new-ticket': 'ticket', 'new-plan': 'action plan', 'new-finding': 'finding' } as Record<string, string>)[id];
  const tabs = session ? ['Summary', 'Calls', 'Recording & moments', 'Transcript', 'AI report', 'Attendance', 'Human review', 'History']
    : call ? ['Summary', 'Recording & moments', 'Transcript', 'AI report', 'Human review', 'History']
      : lesson ? ['Summary', 'Recording & moments', 'Transcript', 'Teaching assessment'] : ['Summary'];
  const tabId = (label: string) => label.toLowerCase().replaceAll(' ', '-');
  const tab = tabs.find(label => tabId(label) === params.get('detail')) || 'Summary';
  const title = session ? `${session.kind === 'PR' ? 'Progress review' : 'Monthly coaching'} · ${session.learner}` : call ? `Call review · ${call.employee}` : response ? response.type : lesson?.title || ticket?.title || plan?.title || (newKind ? `New ${newKind}` : 'Record unavailable');
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const element = dialog.current;
    element?.showModal();
    return () => { element?.close(); previous?.focus(); };
  }, []);
  const close = () => update({ record: null, detail: null });
  const draft = drafts[id] || {};
  return <dialog ref={dialog} className={styles.dialog} aria-labelledby="quality-record-title" onCancel={event => { event.preventDefault(); close(); }}>
    <div className={styles.dialogHeader}><div><span className={styles.eyebrow}>QUALITY HUB · SAMPLE RECORD</span><h2 id="quality-record-title">{title}</h2><p>{id} · Changes here affect this preview only</p></div><button className={styles.iconButton} aria-label="Close record" onClick={close}><X size={22} /></button></div>
    <nav className={styles.detailNav} aria-label="Record details">{tabs.map(label => <Link key={label} to={href({ detail: tabId(label) })} aria-current={tab === label ? 'page' : undefined}>{label}</Link>)}</nav>
    <div className={styles.dialogBody}>
      {tab === 'Summary' && <>
        {newKind && <NewWorkForm kind={newKind} readOnly={readOnly} />}
        {session && <><div className={styles.statStrip}><div><span>Session date</span><strong>{dateLabel(session.date)}</strong></div><div><span>Coach</span><strong>{session.coach}</strong></div><div><span>Programme</span><strong>{session.programme}</strong></div><div><span>Duration</span><strong>{session.duration} minutes</strong></div></div>
          <div className={styles.grid2}><Panel title="AI assessment" description="Separate from the human assessment"><Badge tone={session.state === 'Completed' ? session.rag : 'neutral'}>{session.state === 'Completed' ? `${session.rag} · ${session.score} / 5` : session.state}</Badge><p>{rubrics[session.kind].version}</p><Link to={href({ detail: 'ai-report' })}>Inspect AI report →</Link></Panel><Panel title="Human IQA review" description={`Allocated to ${session.reviewer}`}><Badge tone={session.review === 'Signed' ? 'green' : 'neutral'}>{session.review}</Badge><p>{session.review === 'Signed' ? 'The sample signed review is read-only.' : 'Review the evidence and complete the approved assessment form.'}</p><Link to={href({ detail: 'human-review' })}>Open human assessment →</Link></Panel></div>
          <Panel title="Session evidence" description="The future integration will load evidence belonging to this exact session."><div className={styles.buttonRow}><Link to={href({ detail: 'transcript' })}><FileText size={16} /> Transcript</Link><Link to={href({ detail: 'recording-&-moments' })}><PlayCircle size={16} /> Recording</Link><Link to={href({ detail: 'attendance' })}><CheckCircle2 size={16} /> Attendance</Link></div></Panel></>}
        {call && <><div className={styles.statStrip}><div><span>Employee</span><strong>{call.employee}</strong></div><div><span>Call date</span><strong>{dateLabel(call.date)}</strong></div><div><span>Line</span><strong>{call.line}</strong></div><div><span>Duration</span><strong>{call.duration}</strong></div></div><Panel title="Call assessment"><Badge>{call.answered ? 'Answered' : 'Not answered'}</Badge><Badge>AI: {call.rating}</Badge><Badge>Human: {call.review}</Badge><p>{call.answered ? 'Recording, transcript and review controls are available in the tabs above.' : 'This call was not answered and cannot be assessed.'}</p></Panel></>}
        {response && <Panel title="Completed feedback response" description={`${response.name} · ${dateLabel(response.date)}`}><Badge tone={response.sentiment === 'Positive' ? 'green' : response.sentiment === 'Negative' ? 'red' : 'amber'}>{response.sentiment} · {response.score}/100</Badge><blockquote className={styles.quote}>{response.text}</blockquote><p className={styles.muted}>Synthetic response. No real respondent data is included.</p></Panel>}
        {lesson && <><div className={styles.statStrip}><div><span>Tutor</span><strong>{lesson.tutor}</strong></div><div><span>Group</span><strong>{lesson.group}</strong></div><div><span>Session date</span><strong>{dateLabel(lesson.date)}</strong></div><div><span>Learners</span><strong>{lesson.learners}</strong></div></div><Panel title="Teaching quality" description={lesson.programme}><Badge tone={lesson.score.toLowerCase()}>{lesson.score}</Badge><p>Review the whole class against the teaching observation criteria.</p><Link to={href({ detail: 'teaching-assessment' })}>Open teaching assessment →</Link></Panel></>}
        {ticket && <><div className={styles.statStrip}><div><span>Owner</span><strong>{ticket.owner}</strong></div><div><span>Priority</span><strong>{ticket.priority}</strong></div><div><span>Due date</span><strong>{dateLabel(ticket.due)}</strong></div><div><span>Status</span><strong>{ticket.status}</strong></div></div><Panel title="Finding and corrective action" description={ticket.source}><p>{ticket.description}</p><div className={styles.workflowSteps}>{['Open', 'Assigned', 'In progress', 'Awaiting verification', 'Resolved'].map(stage => <Badge key={stage} tone={stage === ticket.status ? 'purple' : 'neutral'}>{stage}</Badge>)}</div></Panel><Panel title="Proposed solution" description="Preview a response. Submission and verification will be connected later."><label className={styles.filter}>Solution and evidence<textarea rows={5} readOnly={readOnly} placeholder="Describe the action taken and its supporting evidence" value={note} onChange={event => setNote(event.target.value)} /></label><button className={styles.primaryButton} disabled>Submit for verification · not connected</button></Panel></>}
        {plan && <Panel title="Improvement steps" description={`${plan.owner} · Due ${dateLabel(plan.due)}`}><Progress value={plan.completed} total={plan.steps.length} label={plan.title} /><ol className={styles.planSteps}>{plan.steps.map((step, i) => <li key={step}><CheckCircle2 size={20} className={i < plan.completed ? styles.completeIcon : styles.pendingIcon} /><div><strong>{step}</strong><p>{i < plan.completed ? 'Completed · sample evidence recorded' : 'Pending · evidence and verification required'}</p></div><Badge>{i < plan.completed ? 'Complete' : 'Pending'}</Badge></li>)}</ol><p className={styles.notice}>Effectiveness verification and ticket closure remain separate from completing the steps.</p></Panel>}
        {!session && !call && !response && !lesson && !ticket && !plan && !newKind && <p className={styles.notice}>This sample record was not found. Close this panel and select another record.</p>}
      </>}
      {tab === 'Calls' && <Panel title="Linked calls"><p>No call has been verified as belonging to this sample session.</p><p className={styles.muted}>The integration must establish the session link before a call is shown as evidence.</p></Panel>}
      {tab === 'Recording & moments' && <><div className={styles.mediaPlaceholder}><PlayCircle size={52} /><h3>Recording not connected</h3><p>Playback and evidence moments will appear here when the session recording is linked.</p></div><Panel title="Evidence moments"><p>No verified moments are available in the UI preview.</p></Panel></>}
      {tab === 'Transcript' && <Panel title="Transcript" description="Speaker labels, timestamps and original wording will be preserved."><div className={styles.notice}>No source transcript is connected to this preview record.</div></Panel>}
      {tab === 'Attendance' && <Panel title="Session attendance" description="Attendance must be verified against this exact session."><DataTable headers={['Participant', 'Role', 'Verified duration']}><tr><td>{session?.learner}</td><td>Learner</td><td>Not connected</td></tr><tr><td>{session?.coach}</td><td>Coach</td><td>Not connected</td></tr></DataTable></Panel>}
      {tab === 'AI report' && <Panel title="AI assessment report" description={session ? rubrics[session.kind].version : 'Call quality assessment'}><div className={styles.notice}>{session?.state === 'Queued' ? 'This sample report illustrates the queued state.' : session?.state === 'Failed' ? 'This sample report illustrates the failed state. Source evidence remains available independently.' : 'The summary rating is synthetic. No AI report or evidence excerpts have been generated for this preview.'}</div><p>Each criterion will display its score, rationale, linked evidence and limitations separately from the human review.</p><button className={styles.primaryButton} disabled>Request analysis · not connected</button></Panel>}
      {tab === 'Human review' && session && <><div className={styles.previewNotice}>Preview form · Drafts remain in this panel until it is closed. Saving and sign-off are not connected.</div><AssessmentForm definition={rubrics[session.kind]} sessionId={id} sourceVersion="preview-v1" assessment={null} draft={session.review === 'Signed' ? Object.fromEntries(rubrics[session.kind].criteria.map(criterion => [criterion.id, { score: criterion.scores.includes(session.score) ? session.score : criterion.scores[0], explanation: 'Synthetic signed review for interface demonstration.' }])) : draft} readOnly={readOnly} signed={session.review === 'Signed'} onChange={(criterionId, answer) => setDrafts(current => ({ ...current, [id]: { ...current[id], [criterionId]: answer } }))} /><div className={styles.stickyActions}><span>{Object.values(draft).filter(answer => answer.score !== null && answer.explanation.trim()).length} criteria drafted</span><button className={styles.primaryButton} disabled>Save & sign off · not connected</button></div></>}
      {tab === 'Human review' && call && <Panel title="Human call review">{!call.answered ? <p>This unanswered call is not assessable.</p> : <CallReviewForm readOnly={readOnly || call.review === 'Signed'} />}</Panel>}
      {tab === 'History' && <Panel title="Review history"><p>{session?.review === 'Signed' || call?.review === 'Signed' ? 'This sample represents a signed review. Signed content is read-only.' : 'No signed human review is recorded for this sample.'}</p><p className={styles.muted}>The live history will show source versions, reviewer identity and sign-off timestamps.</p></Panel>}
      {tab === 'Teaching assessment' && <TeachingForm readOnly={readOnly} />}
    </div>
  </dialog>;
}
function NewWorkForm({ kind, readOnly }: { kind: string; readOnly: boolean }) {
  const [steps, setSteps] = useState(['']);
  return <form className={styles.assessment} onSubmit={event => event.preventDefault()}><p className={styles.previewNotice}>Preview the {kind} form. Creation and saving will be connected later.</p>
    <fieldset disabled={readOnly}><label>Title<input required maxLength={200} placeholder={`Describe this ${kind}`} /></label>
      <div className={styles.grid2}><label>Owner<select defaultValue=""><option value="">Select an owner</option>{reviewers.map(name => <option key={name}>{name}</option>)}</select></label><label>Due date<input type="date" /></label></div>
      <div className={styles.grid2}><label>{kind === 'finding' ? 'Severity' : 'Priority'}<select defaultValue="Medium"><option>Low</option><option>Medium</option><option>High</option></select></label><label>Source<select defaultValue=""><option value="">Choose a source</option><option>Session IQA</option><option>Call quality</option><option>Respondent feedback</option><option>Live teaching</option><option>Internal finding</option></select></label></div>
      <label>Description and evidence<textarea rows={5} required placeholder="Describe the concern, evidence and required outcome" /></label>
      {kind === 'action plan' && <div><h3>Required steps</h3>{steps.map((step, i) => <label key={i}>Step {i + 1}<input value={step} onChange={event => setSteps(current => current.map((value, index) => index === i ? event.target.value : value))} /></label>)}<button type="button" onClick={() => setSteps(current => [...current, ''])}>+ Add step</button><label>Effectiveness measure<textarea rows={3} placeholder="How will you verify that the action was effective?" /></label></div>}
    </fieldset><button className={styles.primaryButton} disabled>Create {kind} · not connected</button>
  </form>;
}
function CallReviewForm({ readOnly }: { readOnly: boolean }) {
  return <form className={styles.assessment} onSubmit={event => event.preventDefault()}>
    <p className={styles.notice}>Engagement call checklist v1 · Proposed checklist from the reference workspace; confirmation and saving are not connected.</p>
    <fieldset disabled={readOnly}>{['Contact outcome', 'Next-step clarity', 'Follow-up ownership'].map(label => <div className={styles.card} key={label}>
      <label>{label}<select defaultValue="Pending"><option>Pass</option><option>Fail</option><option>Pending</option><option>N/A</option></select></label>
      <label>Evidence reference for {label}<input placeholder="Recording timestamp or reason evidence is unavailable" /></label>
      <label>Reviewer note for {label}<textarea rows={2} /></label>
    </div>)}<div className={styles.grid2}><label>Human score (0–100)<input type="number" min={0} max={100} /></label><label>Final decision<input placeholder="Reviewer’s final judgement" /></label></div>
      {['Summary', 'Strengths', 'Improvements'].map(label => <label key={label}>{label}<textarea rows={3} /></label>)}
    </fieldset><p className={styles.muted}>The human score is separate from AI ratings. Signed reviews are read-only.</p><button className={styles.primaryButton} disabled>Save review · not connected</button>
  </form>;
}
function TeachingForm({ readOnly }: { readOnly: boolean }) {
  return <div className={styles.assessment}>
    <h2>{teachingDefinition.title}</h2>
    <p className={styles.previewNotice}>Approved teaching criteria · Preview only. Responses are not submitted.</p>
    {teachingDefinition.sections.map(section => <section key={section.id}>
      <h3>{section.title}</h3>
      {section.criteria.map(criterion => <article className={styles.card} key={criterion.id}>
        <h3>{criterion.text}</h3>
        {'descriptors' in criterion && criterion.descriptors && <details className={styles.descriptors}>
          <summary>Reference descriptors</summary>
          <dl>{Object.entries(criterion.descriptors).map(([rating, text]) => <div key={rating}><dt>{rating}</dt><dd>{String(text)}</dd></div>)}</dl>
        </details>}
        {criterion.type === 'rating' ? <label>Human judgement<select disabled={readOnly} defaultValue="">
          <option value="">Choose a rating</option>
          {['Gold', 'Green', 'Amber', 'Red', ...('allowNa' in criterion && criterion.allowNa ? ['N/A'] : [])].map(value => <option key={value}>{value}</option>)}
        </select></label> : <label>Session context<input disabled={readOnly} placeholder="Enter sample context" /></label>}
        <label>Evidence and feedback<textarea rows={3} readOnly={readOnly} /></label>
      </article>)}
    </section>)}
    <button className={styles.primaryButton} disabled>Save teaching review · not connected</button>
  </div>;
}
