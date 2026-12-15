import { useEffect, useRef, useState } from 'react';
import { askStudioAI, type AIAction, type AIMessage, type AISelection, type AISource } from './api';
import type { PlatformReply } from './platformKnowledge';
import { intelligenceTopics, monthlySubmissionAnswer, navigationRequest, destinationLabel, type IntelligenceDestination } from './intelligence';
import type { ResponseBlock } from './responseTypes';
import { useReminderAnswer } from './useReminderAnswer';

export type ChatMessage = AIMessage & { id: number; actions?: AIAction[]; sources?: AISource[]; incomplete?: boolean; platformFeatures?: string[]; controls?: string[];
  privateFacts?: boolean; privateQuestion?: string; destinations?: IntelligenceDestination[]; blocks?: ResponseBlock[] };

/** Memory only, owned by the mounted learner/week/activity scope. */
export function useStudioChat(identity: { kind: string; id: string }, selection: AISelection | null,
  localReply?: (text: string, previousFeatures: string[]) => PlatformReply | null,
  screenReply?: (text: string) => PlatformReply | null) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const controller = useRef<AbortController | null>(null);
  const counter = useRef(0);
  const retryText = useRef('');
  const retryHistory = useRef<ChatMessage[]>([]);
  const reminderAnswer = useReminderAnswer();
  useEffect(() => () => controller.current?.abort(), []);
  const clear = () => {
    controller.current?.abort(); controller.current = null;
    setMessages([]); setError(''); setStatus(''); setPending(false); retryText.current = '';
  };
  const stop = () => {
    controller.current?.abort(); controller.current = null;
    setPending(false); setStatus(''); setError('Answer stopped. You can retry your question.');
  };
  const send = async (text: string, retry = false) => {
    text = text.trim();
    if (!text || text.length > 3000 || controller.current) return;
    const prior = retry ? retryHistory.current : messages.filter(m => !m.incomplete);
    const previousFact = [...prior].reverse().find(m => m.role === 'user' && m.privateFacts);
    const resolvedText = previousFact && /^(?:and |what about )?(?:last month|this month|next month|\d{4}-\d{2})[?.! ]*$/i.test(text)
      ? (previousFact.privateQuestion ?? previousFact.content).replace(/\b(?:\d{4}-\d{2}|(?:last|this|next) month)\b/gi, '') + ' ' + text : text;
    const topics = intelligenceTopics(resolvedText);
    const navigation = navigationRequest(text);
    if (navigation) {
      setMessages([...prior, { id: ++counter.current, role: 'user' as const, content: text },
        { id: ++counter.current, role: 'assistant' as const, content: `Use the button below to open ${destinationLabel(navigation)}.`, destinations: [navigation] }].slice(-40));
      setError(''); setStatus(''); retryText.current = ''; return;
    }
    const local = screenReply?.(text) ?? (!topics.length ? localReply?.(text, prior.at(-1)?.platformFeatures ?? []) : null);
    if (local) {
      const pair: ChatMessage[] = [{ id: ++counter.current, role: 'user', content: text, privateFacts: local.screenGuidance },
        { id: ++counter.current, role: 'assistant', content: local.text, actions: local.actions,
          platformFeatures: local.platformFeatures, controls: local.controls, privateFacts: local.screenGuidance, blocks: local.blocks }];
      setMessages([...prior, ...pair].slice(-40)); setError(''); setStatus(''); retryText.current = ''; return;
    }
    if (!selection && (!topics.length || topics.some(topic => ['week', 'module', 'certificate'].includes(topic))
      && !topics.some(topic => ['actions', 'submission', 'meetings'].includes(topic)))) {
      setError('Choose an assigned week for curriculum questions. You can still ask how Studio features work.'); return;
    }
    const user: ChatMessage = { id: ++counter.current, role: 'user', content: text, privateFacts: !!topics.length, privateQuestion: resolvedText };
    const answer: ChatMessage = { id: ++counter.current, role: 'assistant', content: '', incomplete: true, privateFacts: !!topics.length };
    retryText.current = text; retryHistory.current = prior;
    setMessages([...prior, user, answer].slice(-40)); setError(''); setPending(true); setStatus('Checking your selected week…');
    const request = new AbortController(); controller.current = request;
    let timedOut = false;
    const timeout = window.setTimeout(() => { timedOut = true; request.abort(); }, 75000);
    let history: AIMessage[] = [...prior.filter(m => !m.privateFacts), { ...user, content: resolvedText }].slice(-11).map(({ role, content }) => ({ role, content: content.slice(0, 3000) }));
    while (history.length > 1 && history.reduce((total, m) => total + m.content.length, 0) > 12000) history = history.slice(1);
    try {
      let prefix = '';
      if (topics.includes('actions')) {
        const reply = await reminderAnswer(request.signal);
        if (controller.current !== request) return;
        setMessages(current => current.map(m => m.id !== answer.id ? m : { ...m, content: reply.text, blocks: reply.blocks, destinations: reply.destinations, incomplete: false }));
        if (!topics.some(topic => !['actions', 'week'].includes(topic))) return;
        setMessages(current => current.map(m => m.id !== answer.id ? m : { ...m, content: m.content + '\n\n', incomplete: true }));
        prefix += reply.text + '\n\n';
      }
      if (topics.includes('submission')) {
        const monthly = await monthlySubmissionAnswer(identity, resolvedText, request.signal);
        if (controller.current !== request) return;
        setMessages(current => current.map(m => m.id !== answer.id ? m : {
          ...m, content: m.content + monthly.text, blocks: [...(m.blocks ?? []), ...monthly.blocks], destinations: [...new Set([...(m.destinations ?? []), ...monthly.destinations])], incomplete: false,
        }));
        // Other requested facts use the server's canonical readers below.
        if (!topics.some(topic => !['submission', 'week'].includes(topic))) return;
        setMessages(current => current.map(m => m.id !== answer.id ? m : { ...m, content: m.content + '\n\n', incomplete: true }));
        prefix += monthly.text + '\n\n';
      }
      await askStudioAI(identity.kind, identity.id, selection, history, request.signal, event => {
        if (controller.current !== request) return;
        if (event.type === 'status') setStatus(event.text);
        else {
          setStatus(event.type === 'delta' ? 'Studio AI is responding…' : '');
          setMessages(current => current.map(m => m.id !== answer.id ? m : event.type === 'delta'
            ? { ...m, content: m.content + event.text } : { ...m, actions: event.actions, sources: event.sources,
              blocks: [...(m.blocks ?? []), ...(event.blocks?.length ? event.blocks : [{ kind: 'markdown' as const, text: m.content.slice(prefix.length) }])],
              privateFacts: m.privateFacts || event.privateFacts, destinations: [...new Set([...(m.destinations ?? []), ...(event.destinations ?? [])])], controls: event.controls, incomplete: false }));
        }
      });
    } catch (failure) {
      if (controller.current === request) {
        setMessages(current => current.map(m => m.id === answer.id ? { ...m, incomplete: true, actions: undefined, sources: undefined } : m));
        setError(timedOut ? 'Studio AI took too long. Please retry.'
          : failure instanceof Error ? failure.message : 'Studio AI is unavailable. Please retry.');
      }
    } finally {
      window.clearTimeout(timeout);
      if (controller.current === request) { controller.current = null; setPending(false); setStatus(''); }
    }
  };
  return { messages, pending, error, status, clear, stop, send, retry: () => send(retryText.current, true) };
}
