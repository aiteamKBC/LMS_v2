import { useId } from 'react';
import type { HubAssessment, HubDefinition, HumanAnswer } from './contracts';
import styles from './QualityHub.module.css';

export function AssessmentForm({ definition, sessionId, sourceVersion, assessment, draft, readOnly, signed, onChange }: {
  definition: HubDefinition | null;
  sessionId: string;
  sourceVersion: string;
  assessment: HubAssessment | null;
  draft: Record<string, HumanAnswer>;
  readOnly: boolean;
  signed: boolean;
  onChange: (criterionId: string, answer: HumanAnswer) => void;
}) {
  const prefix = useId();
  if (!definition) return <section className={styles.notice} role="status">
    <h2>The approved assessment form is unavailable</h2>
    <p>The versioned criteria and evidence rules must be configured before this session can be assessed.</p>
  </section>;
  const matches = assessment?.sessionId === sessionId && assessment.sourceVersion === sourceVersion
    && assessment.formVersion === definition.version;
  const answers = new Map(matches ? assessment.answers.map(answer => [answer.id, answer]) : []);
  const editable = !readOnly && !signed;
  return <section aria-label={definition.title} className={styles.assessment}>
    <div className={styles.sectionHeading}><div><h2>{definition.title}</h2>
      <p>{definition.criteria.length} criteria · {definition.version}</p></div>
      <span className={styles.badge}>{signed ? 'Signed review · Read-only' : readOnly ? 'Read-only' : 'Human review draft'}</span>
    </div>
    {definition.evidenceInstructions && <details className={styles.guidance}><summary>Evidence instructions</summary>{definition.evidenceInstructions}</details>}
    {assessment && !matches && <p className={styles.notice} role="status">
      This AI assessment belongs to a different form or evidence version. Its suggestions cannot be adopted into this draft.
    </p>}
    {definition.criteria.map((criterion, index) => {
      const ai = answers.get(criterion.id);
      const human = draft[criterion.id] ?? { score: null, explanation: '' };
      const hasHumanWork = human.score !== null || human.explanation.trim() !== '';
      const adopt = () => {
        if (!editable || !ai || !assessment || !matches || hasHumanWork) return;
        onChange(criterion.id, { score: ai.score, explanation: ai.explanation,
          adoptedFrom: { inputFingerprint: assessment.inputFingerprint, criterionId: criterion.id,
            sourceVersion: assessment.sourceVersion, formVersion: assessment.formVersion } });
      };
      return <article key={criterion.id} className={styles.card}>
        <h3>{index + 1}. {criterion.label}</h3>
        <p>{criterion.evidenceInstructions}</p>
        {Object.keys(criterion.descriptors).length > 0 && <details className={styles.descriptors}><summary>Reference descriptors</summary>
          <dl>{Object.entries(criterion.descriptors).map(([name, text]) => <div key={name}>
            <dt>{name.charAt(0).toUpperCase() + name.slice(1)}</dt><dd>{text}</dd>
          </div>)}</dl>
        </details>}
        <div className={styles.answerGrid}>
          <div className={styles.aiAnswer}>
            <h4>AI-generated suggestion</h4>
            {ai ? <>
              <p><span className={`${styles.badge} ${styles[ai.rag]}`}>{ai.score} / 5 · {ai.status}</span>
                {ai.deterministic && <span className={styles.badge}>Calculated from verified data</span>}</p>
              <p>{ai.explanation}</p>
              {ai.evidence.map(evidence => <figure key={evidence.id} className={styles.evidence}>
                <blockquote>{evidence.text}</blockquote>
                <figcaption>{evidence.speaker || 'Speaker not recorded'}
                  {evidence.timestamp && ` · ${evidence.timestamp}`} · {evidence.sourceReference}</figcaption>
              </figure>)}
              {ai.limitations.length > 0 && <div className={styles.limitations}><strong>Evidence limitations</strong>
                <ul>{ai.limitations.map((text, limitationIndex) => <li key={limitationIndex}>{text}</li>)}</ul></div>}
              {editable && <><button type="button" onClick={adopt} disabled={hasHumanWork}>
                Use suggestion in empty draft</button>
                {hasHumanWork && <p className={styles.muted}>Your existing answer is preserved.</p>}</>}
            </> : <p className={styles.muted}>No current AI suggestion is available.</p>}
          </div>
          <div>
            <h4>Human assessment</h4>
            <label htmlFor={`${prefix}-${criterion.id}-score`}>Score for {criterion.label}</label>
            <select id={`${prefix}-${criterion.id}-score`} value={human.score ?? ''} disabled={!editable}
              onChange={event => onChange(criterion.id, { ...human, score: event.target.value === '' ? null : Number(event.target.value) })}>
              <option value="">Choose a score</option>
              {criterion.scores.map(score => <option key={score} value={score}>{score} / 5</option>)}
            </select>
            <label htmlFor={`${prefix}-${criterion.id}-explanation`}>Evidence and judgement for {criterion.label}</label>
            <textarea id={`${prefix}-${criterion.id}-explanation`} rows={5} value={human.explanation} readOnly={!editable}
              onChange={event => onChange(criterion.id, { ...human, explanation: event.target.value })} />
            {human.adoptedFrom && <p className={styles.muted}>Started from an explicitly adopted AI suggestion. Human review is still required.</p>}
          </div>
        </div>
      </article>;
    })}
  </section>;
}
