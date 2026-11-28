import { useEffect, useRef, useState } from 'react';

export type LearningStatements = { whatYouLearned: string; understood: string; gainedSkills: string };

export function useLearningStatements(answer: string, learnerId: string, learnerKind: string, activityId: string, enabled: boolean,
  current: LearningStatements, apply: (result: Partial<LearningStatements>) => void, answerFile?: { id: string; name: string },
  onAnswerExtracted?: (text: string, previousAnswer: string) => void) {
  const [status, setStatus] = useState('');
  const [phase, setPhase] = useState<'loading' | 'success' | 'error'>('loading');
  const latest = useRef({ current, apply, answer, onAnswerExtracted });
  latest.current = { current, apply, answer, onAnswerExtracted };
  const requestRef = useRef<AbortController | null>(null);
  const [generating, setGenerating] = useState(false);
  const requestAnswer = answerFile?.id ? undefined : answer;
  useEffect(() => {
    requestRef.current?.abort(); requestRef.current = null;
    setGenerating(false); setStatus('');
    return () => { requestRef.current?.abort(); requestRef.current = null; };
  }, [requestAnswer, answerFile?.id, learnerId, learnerKind, activityId, enabled]);
  const canGenerate = enabled && (Boolean(answerFile?.id) || answer.trim().split(/\s+/).filter(Boolean).length >= 120) && !generating;
  const generate = async (automatic = false) => {
    if (!canGenerate || requestRef.current) return;
    const snapshot = { ...latest.current.current };
    const previousAnswer = latest.current.answer;
    const controller = new AbortController();
    requestRef.current = controller;
    setGenerating(true); setPhase('loading');
    setStatus(automatic ? 'Reading your uploaded file and preparing learning statements…' : 'Generating learning statements from your answer…');
    try {
      const response = await fetch('/learner_api/reflection/learning-statements/', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
        body: JSON.stringify({ ...(answerFile?.id ? { answerFileId: answerFile.id } : { text: answer }), learnerId, learnerKind, activityId }),
      });
      const result = await response.json();
      if (controller.signal.aborted) return;
      if (answerFile?.id && (automatic || !previousAnswer.trim())
        && typeof result.answerText === 'string' && latest.current.answer === previousAnswer) {
        latest.current.onAnswerExtracted?.(result.answerText, previousAnswer);
      }
      if (!response.ok) throw new Error(result.error || 'Generation failed.');
      const update: Partial<LearningStatements> = {};
      for (const field of Object.keys(snapshot) as (keyof LearningStatements)[]) {
        if (typeof result[field] === 'string' && result[field].trim() && latest.current.current[field] === snapshot[field]
          && (!automatic || !snapshot[field].trim())) update[field] = result[field];
      }
      if (Object.keys(update).length) latest.current.apply(update);
      setPhase('success');
      setStatus(Object.keys(update).length
        ? 'Learning statements updated. Review them and add any missing details from your own experience.'
        : 'No learning statements were changed. Your existing answers have been kept.');
    } catch (error) {
      if (!controller.signal.aborted) {
        setPhase('error');
        setStatus(error instanceof Error ? error.message : 'Generation failed. You can write the statements yourself.');
      }
    } finally {
      if (requestRef.current === controller) { requestRef.current = null; setGenerating(false); }
    }
  };
  return { status, phase, generating, canGenerate, generate };
}
