import { useEffect, useRef, useState } from 'react';

export type LearningStatements = { whatYouLearned: string; understood: string; gainedSkills: string };

// The server stops scanned files after a minute and the AI after 75 seconds;
// this only catches a request that never comes back.
const GENERATION_TIMEOUT_MS = 150_000;
// Matches the server's limit for answer text (typed or read from a file).
const MAX_ANSWER_CHARS = 100_000;
const FIELD_LABELS: Record<keyof LearningStatements, string> = {
  whatYouLearned: 'I learned', understood: 'I understood', gainedSkills: 'I gained skills in',
};

/** A gateway timeout or sign-in page is HTML, not JSON; never show the parser error. */
async function readResult(response: Response): Promise<Record<string, unknown>> {
  try {
    const parsed: unknown = typeof response.text === 'function' ? JSON.parse(await response.text()) : await response.json();
    return parsed && typeof parsed === 'object' ? parsed as Record<string, unknown> : {};
  } catch {
    return {};
  }
}

function failureMessage(status: number) {
  if (status === 401 || status === 403) return 'Your session has expired. Sign in again, then generate the learning statements.';
  if (status === 408 || status === 502 || status === 503 || status === 504) {
    return 'This is taking longer than expected. Try again in a moment, or write the learning statements yourself.';
  }
  return 'Could not generate learning statements. Try again, or write them yourself.';
}

export function useLearningStatements(answer: string, learnerId: string, learnerKind: string, activityId: string, enabled: boolean,
  current: LearningStatements, apply: (result: Partial<LearningStatements>) => void, answerFile?: { id: string; name: string },
  onAnswerExtracted?: (text: string, previousAnswer: string) => void) {
  const [status, setStatus] = useState('');
  const [phase, setPhase] = useState<'loading' | 'success' | 'error'>('loading');
  const latest = useRef({ current, apply, answer, onAnswerExtracted });
  latest.current = { current, apply, answer, onAnswerExtracted };
  const requestRef = useRef<AbortController | null>(null);
  const [generating, setGenerating] = useState(false);
  // Editing the answer must not cancel a running request silently; the result
  // then explains that the answer changed. Only a different file, learner or
  // activity cancels it.
  useEffect(() => {
    requestRef.current?.abort(); requestRef.current = null;
    setGenerating(false); setStatus('');
    return () => { requestRef.current?.abort(); requestRef.current = null; };
  }, [answerFile?.id, learnerId, learnerKind, activityId, enabled]);
  const canGenerate = enabled && (Boolean(answerFile?.id) || answer.trim().split(/\s+/).filter(Boolean).length >= 120) && !generating;
  /** `replaceExisting` is the learner's confirmed choice to swap their statements for the new file's drafts. */
  const generate = async (automatic = false, replaceExisting = false) => {
    if (!canGenerate || requestRef.current) return;
    const snapshot = { ...latest.current.current };
    const previousAnswer = latest.current.answer;
    const useAnswerFile = Boolean(answerFile?.id) && (automatic || previousAnswer.trim().split(/\s+/).filter(Boolean).length < 120);
    if (!useAnswerFile && previousAnswer.length > MAX_ANSWER_CHARS) {
      setPhase('error');
      setStatus(`Your answer is too long to draft statements from (over ${MAX_ANSWER_CHARS.toLocaleString('en-GB')} characters). Shorten it, or write the statements yourself.`);
      return;
    }
    const controller = new AbortController();
    requestRef.current = controller;
    let timedOut = false;
    const timer = window.setTimeout(() => { timedOut = true; controller.abort(); }, GENERATION_TIMEOUT_MS);
    setGenerating(true); setPhase('loading');
    setStatus(automatic && useAnswerFile
      ? 'Reading your uploaded file and preparing learning statements… Scanned files can take up to a minute. You can carry on while this runs.'
      : 'Generating learning statements from your answer…');
    try {
      const response = await fetch('/learner_api/reflection/learning-statements/', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
        body: JSON.stringify({ ...(useAnswerFile ? { answerFileId: answerFile!.id } : { text: previousAnswer }), learnerId, learnerKind, activityId }),
      });
      const result = await readResult(response);
      if (controller.signal.aborted) return;
      if (!useAnswerFile && latest.current.answer !== previousAnswer) {
        setPhase('error');
        setStatus('Your answer changed while the statements were being drafted, so they were not added. Click Generate learning statements again to use your latest answer.');
        return;
      }
      if (useAnswerFile && (automatic || !previousAnswer.trim())
        && typeof result.answerText === 'string' && latest.current.answer === previousAnswer) {
        latest.current.onAnswerExtracted?.(result.answerText, previousAnswer);
      }
      if (!response.ok) throw new Error(typeof result.error === 'string' && result.error ? result.error : failureMessage(response.status));
      const update: Partial<LearningStatements> = {};
      for (const field of Object.keys(snapshot) as (keyof LearningStatements)[]) {
        if (typeof result[field] === 'string' && result[field].trim() && latest.current.current[field] === snapshot[field]
          && (!automatic || replaceExisting || !snapshot[field].trim())) update[field] = result[field];
      }
      if (Object.keys(update).length) latest.current.apply(update);
      const shortFields = (Array.isArray(result.shortFields) ? result.shortFields : [])
        .filter((field): field is keyof LearningStatements => typeof field === 'string' && field in update);
      const missing = (Object.keys(snapshot) as (keyof LearningStatements)[])
        .filter(field => !(update[field] || latest.current.current[field]).trim());
      if (missing.length && !Object.keys(update).length) {
        setPhase('error');
        setStatus('No learning statements could be drafted from this answer. Add concrete details about what you learned, understood and practised, then try again.');
      } else if (shortFields.length) {
        // Drafts under 20 words would only fail later, at the final check.
        setPhase('error');
        setStatus(`Learning statements drafted, but ${shortFields.map(field => `“${FIELD_LABELS[field]}…”`).join(' and ')} `
          + `${shortFields.length === 1 ? 'is' : 'are'} under 20 words. Add detail from your own experience to reach 20 words before submitting.`);
      } else {
        setPhase('success');
        setStatus(missing.length
          ? 'Some learning statements were drafted. Add more detail to your answer for the empty fields, then try again.'
          : Object.keys(update).length
            ? 'Learning statements updated. Review them and add any missing details from your own experience.'
            : 'No learning statements were changed. Your existing answers have been kept.');
      }
    } catch (error) {
      if (timedOut) {
        setPhase('error');
        setStatus('This is taking too long. Try again in a moment, or write the learning statements yourself.');
      } else if (!controller.signal.aborted) {
        setPhase('error');
        setStatus(error instanceof Error && !(error instanceof TypeError)
          ? error.message
          : 'Could not reach the server. Check your connection and try again, or write the statements yourself.');
      }
    } finally {
      window.clearTimeout(timer);
      if (requestRef.current === controller) { requestRef.current = null; setGenerating(false); }
    }
  };
  return { status, phase, generating, canGenerate, generate };
}
