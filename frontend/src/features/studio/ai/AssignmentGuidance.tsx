import { MONTHLY_STEPS } from '@/api/monthlyAssignment';
import { GuidanceScreenRegistration } from './GuidanceProvider';
import { type GuidanceAction } from './guidance';

// Labels describe existing UI, never a learner answer or an untrusted server message.
const fields: Record<string, [string, string]> = {
  answer: ['Your answer', 'Write your own answer in this field, or use Choose file to upload an answer. Follow the requirements shown on the page.'],
  learning: ['Learning statements', 'Review and complete all three learning statements in your own words.'],
  evidence: ['Supporting evidence (optional)', 'Evidence is optional. If you choose to attach it, use the existing upload or library controls; otherwise select Next when the check finishes.'],
  hours: ['Learning time', 'Record your actual learning time and working dates using the existing time entries. Follow any date or hours validation shown here.'],
  ksbs: ['KSB explanation', 'Review each KSB claim and explain how you applied it.'],
  planned: ['Review planned learning', 'Review the planned learning declaration and confirm it only if it is true.'],
  declarations: ['Learning declarations', 'Read and personally confirm the learning declarations before continuing.'],
  reflection: ['Full-month reflection', 'Review and complete your full-month reflections in the fields shown.'],
  benefit: ['Employer benefit declaration', 'Confirm the employer benefit declaration only after reviewing your work.'],
  impact: ['Impact statements', 'Review and complete the career, job, employer and measurable business impact statements.'],
  action: ['Action plan and EPA', 'Complete your action plan and EPA preparedness using your own experience.'],
  meeting: ['Coaching meeting', 'Use the existing coaching control to select or book an eligible meeting. Any booking must be confirmed by you.'],
  presentation: ['Presentation', 'Prepare and review your presentation, then use the existing export or upload controls. Review confirmation remains your choice.'],
};
const stepKeys = [['answer', 'learning'], ['evidence'], ['hours', 'ksbs', 'planned', 'declarations'], ['reflection'], ['impact', 'benefit'], ['action'], ['meeting', 'presentation'], []];
export function AssignmentGuidance({ step, locked, historical, failed, saving, pending, missing, checkError, saveError = false, checks, ready, canSubmit, preview }: {
  step: number; locked: boolean; historical: boolean; failed: boolean; saving: boolean; pending: boolean;
  missing: string[]; checkError: boolean; saveError?: boolean; checks: { key: string; passed: boolean }[]; ready: boolean; canSubmit: boolean; preview: boolean;
}) {
  const relevant = stepKeys[step] ?? [];
  const actions: GuidanceAction[] = relevant.map(key => ({ target: `assignment-${key}`, label: fields[key][0], instruction: fields[key][1], required: key !== 'evidence' }));
  actions.push({ target: 'assignment-next', label: 'Next', instruction: step === 1
    ? 'Supporting evidence is optional. Select Next to continue when you are ready.' : 'This step passed its current checks. Select Next to save the draft and continue.', enabled: ready && !saving && !failed });
  actions.push({ target: 'assignment-save', label: 'Save draft', instruction: 'Select Save draft to save your current work. Resume it yourself when ready.', enabled: !locked && !saving && !failed });
  actions.push({ target: 'assignment-check', label: 'Run quality checks', instruction: 'Select Run quality checks. The existing service verifies all submission requirements.', enabled: !saving });
  for (const check of checks.filter(item => !item.passed && fields[item.key])) actions.push({ target: `assignment-fix-${check.key}`, label: fields[check.key][0], instruction: `Select this failed check to return to ${fields[check.key][0].toLowerCase()} and correct your work.` });
  actions.push({ target: 'assignment-submit', label: 'Submit assignment', instruction: 'All current quality checks passed. Review your work, then select Submit assignment yourself when ready. I will wait for the saved result.', enabled: canSubmit });
  actions.push({ target: 'assignment-preview', label: 'Preview submission', instruction: 'This assignment is saved as submitted. Select Preview to review the stored submission.' });
  actions.push({ target: 'assignment-preview-close', label: 'Close submission preview', instruction: 'Review the saved submission. Use Close to return to the assignment.' });
  actions.push({ target: 'assignment-reload', label: 'Reload saved submission', instruction: 'The saved submission could not load. Use the existing reload control before editing.' });
  const firstMissing = missing.find(key => fields[key]);
  const failedCheck = checks.find(check => !check.passed && fields[check.key]);
  const next = preview ? 'assignment-preview-close' : failed ? 'assignment-reload' : locked ? 'assignment-preview'
    : saveError ? 'assignment-save' : step === 7 ? canSubmit ? 'assignment-submit' : failedCheck ? `assignment-fix-${failedCheck.key}` : 'assignment-check'
      : pending ? undefined : checkError ? 'assignment-retry-check' : firstMissing ? `assignment-${firstMissing}` : 'assignment-next';
  actions.push({ target: 'assignment-retry-check', label: 'Retry step check', instruction: checkError
    ? 'The step requirements could not be verified. Use Retry step check on the page.' : 'Wait for the existing step check to finish. Your guide will update when the result arrives.' });
  const visible = actions.filter(action => preview ? action.target === next : locked ? action.target === 'assignment-preview'
    : action.target === next || relevant.some(key => action.target === `assignment-${key}`) || action.target === 'assignment-save'
      || (step === 7 ? action.target === 'assignment-check' || action.target === 'assignment-submit' || action.target.startsWith('assignment-fix-') : action.target === 'assignment-next'));
  return <GuidanceScreenRegistration workflow="assignment" page="Monthly Assignment" priority={preview ? 100 : 30}
    dialog={preview ? 'Submission preview' : undefined} step={historical ? 'Historical submission' : locked ? 'Submitted for review' : MONTHLY_STEPS[step]}
    state={historical ? 'readonly' : locked ? 'complete' : saving || pending ? 'loading' : failed || checkError || saveError || !!missing.length ? 'blocked' : 'available'}
    actions={visible} next={next} errors={failed ? ['Saved assignment could not be loaded.'] : saveError ? ['Your work could not be saved. Review the save error and retry Save draft.'] : checkError ? ['Step validation is unavailable.'] : missing.filter(key => fields[key]).map(key => `Review ${fields[key][0].toLowerCase()}.`)} />;
}
