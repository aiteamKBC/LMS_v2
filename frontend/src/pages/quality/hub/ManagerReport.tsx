import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { CheckCircle2, CircleAlert, CircleHelp, Clock3, ClipboardCheck, FileText } from 'lucide-react';
import type { HubAnswer, HubCriterion, HubEvidence } from './contracts';
import type { Session } from './liveData';
import { useHubQuery } from './location';
import { rubrics } from './previewData';
import { assessmentFindings, reportEvidence, reportExplanation } from './reportPresentation';
import { Badge } from './ui';
import css from './SessionDetail.module.css';

const ratings = [
  { tone: 'green', label: 'Green', detail: 'Met', icon: CheckCircle2 },
  { tone: 'amber', label: 'Amber', detail: 'Partially met', icon: CircleAlert },
  { tone: 'red', label: 'Red', detail: 'Not met', icon: CircleAlert },
] as const;

export function ManagerReportLayout({ session, children, enabled = true }: { session: Session; children: ReactNode; enabled?: boolean }) {
  const { params, href, update } = useHubQuery();
  if (!enabled) return <>{children}</>;
  const criteria = rubrics[session.kind].criteria;
  const answers = criteria.map(c => session.answers.find(a => a.id === c.id));
  const current = params.get('criterion') ?? '';
  return <div className={css.managerReport}>
    <section className={css.ratingOverview} aria-label="Report rating summary">
      <div><span>Criteria assessed</span><strong>{answers.filter(Boolean).length}<small> / {criteria.length}</small></strong>
        <small>{answers.filter(a => !a).length} not assessed</small></div>
      {ratings.map(({ tone, label, detail, icon: Icon }) => <div key={tone} data-rating={tone}>
        <span><Icon size={17} aria-hidden="true" />{label}</span>
        <strong>{answers.filter(a => a?.rag === tone).length}</strong><small>{detail}</small>
      </div>)}
    </section>
    <label className={css.criterionSelect}>Jump to a criterion
      <select value={current} onChange={event => update({ criterion: event.target.value || null })}>
        <option value="">Choose a criterion</option>
        {criteria.map((c, i) => <option key={c.id} value={c.id}>{i + 1}. {c.label}</option>)}
      </select>
    </label>
    <aside className={css.criterionIndex}>
      <h3>In this report</h3><p>Choose a criterion to see its evidence.</p>
      <nav aria-label="Report criteria">
        {criteria.map((c, i) => {
          const answer = answers[i];
          const Icon = answer?.rag === 'green' ? CheckCircle2 : answer ? CircleAlert : CircleHelp;
          return <Link key={c.id} to={href({ criterion: c.id })} aria-current={current === c.id ? 'location' : undefined}>
            <span className={css.indexNumber}>{i + 1}</span><span>{c.label}</span>
            <Icon size={17} data-rating={answer?.rag ?? 'neutral'} aria-label={answer ? `${answer.rag} · ${answer.status}` : 'Not assessed'} />
          </Link>;
        })}
      </nav>
    </aside>
    <div className={css.criteriaCards}>{children}</div>
  </div>;
}

export function ManagerReportCriterion({ criterion, index, answer, children }: {
  criterion: HubCriterion; index: number; answer?: HubAnswer; children: ReactNode;
}) {
  const { params } = useHubQuery();
  const Icon = answer?.rag === 'green' ? CheckCircle2 : answer ? CircleAlert : CircleHelp;
  return <section className={`${css.card} ${css.criterionCard}`} data-criterion={criterion.id}
    data-target={params.get('criterion') === criterion.id ? 'true' : undefined} data-rating={answer?.rag ?? 'neutral'}
    aria-labelledby={`criterion-${criterion.id}`}>
    <header>
      <span className={css.criterionNumber}>{index + 1}</span>
      <div><span className={css.criterionEyebrow}>Criterion {index + 1}</span><h3 id={`criterion-${criterion.id}`}>{criterion.label}</h3></div>
      <div className={css.side}><Badge tone={answer?.rag ?? 'neutral'}><Icon size={16} aria-hidden="true" />
        {answer ? `${answer.score} / 5 · ${answer.status}` : 'Not assessed'}</Badge></div>
    </header>
    <div className={css.content}>{children}</div>
  </section>;
}

export function ManagerReportAssessment({ answer }: { answer: HubAnswer }) {
  const findings = assessmentFindings(reportExplanation(answer.explanation));
  return <>
    <section className={css.assessmentFindings} aria-label="Assessment findings">
      <div className={css.findingsHeading}><ClipboardCheck size={19} aria-hidden="true" />
        <h4>Assessment findings</h4><span>Saved AI assessment</span></div>
      {findings.length ? <ul>{findings.map((finding, index) => <li key={index}>{finding}</li>)}</ul>
        : <p>No explanation was supplied with this saved rating.</p>}
      <p className={css.findingsNote}>The rating applies to the whole criterion. These points explain the saved assessment.</p>
    </section>
    {!!answer.limitations.length && <section className={css.assessmentLimits} aria-label="Evidence limitations">
      <h4><CircleAlert size={17} aria-hidden="true" />Evidence limitations</h4>
      <ul>{answer.limitations.map((limitation, index) => <li key={index}>{limitation}</li>)}</ul>
    </section>}
  </>;
}

export function ManagerReportEvidence({ evidence }: { evidence: HubEvidence }) {
  const display = reportEvidence(evidence);
  const Icon = evidence.timestamp ? Clock3 : FileText;
  return <blockquote className={css.reportEvidence}>
    <div><Icon size={16} aria-hidden="true" /><strong>{display.label}</strong><span>{display.meta}</span></div>
    <p>{display.text}</p>
  </blockquote>;
}
