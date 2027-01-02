import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useLocation, useNavigate } from 'react-router-dom';
import { ArrowUpRight, Minus, Send, Trash2, X } from 'lucide-react';
import studioAgentLogo from '@/assets/studio-ai-agent.svg';
import { studentWeekId } from '@/api/weeklyLearning';
import { useReferenceStudio } from '../lovable/context';
import { studioSelectedWeek } from '../learning/model';
import { weekMatches, referenceActivity, isReadingRoomAudio } from '../lovable/model';
import { aiDestination } from './navigation';
import { studioWeekResource } from '../home/studioHomeRead';
import { useStudioChat } from './useStudioChat';
import type { AIAction } from './api';
import { platformGuidance, platformControl, platformCapabilities } from './platformKnowledge';
import { intelligenceDestination, destinationLabel, type IntelligenceDestination } from './intelligence';
import './studioAI.css';
import { guidanceTarget, highlightGuidanceTarget, useGuidanceHighlight, useScreenGuidance } from './guidance';
import { ScreenGuidance } from './ScreenGuidance';
import { ResponseContent } from './ResponseContent';

const suggestions = ['What am I studying this week?', 'Where can I find the weekly podcast?', 'How do I open Learning Point 2?',
  'Where is my KBC Book Reading?', 'How can I access Tutor Conversation?', 'Which activities have I completed?', 'What should I study next?'];

export function StudioAI() {
  const context = useReferenceStudio();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const lastWeek = useRef('');
  if (context.weekly.real?.selectedWeek) lastWeek.current = context.weekly.real.selectedWeek.weekId;
  const activityId = new URLSearchParams(location.search).get('activity') ?? '';
  const scope = JSON.stringify([context.identity, context.moduleId, context.weekId ?? lastWeek.current, activityId]);
  if (!context.identity) return null;
  return <StudioAIConversation key={scope} open={open} onOpen={setOpen} />;
}

function StudioAIConversation({ open, onOpen }: { open: boolean; onOpen: (open: boolean) => void }) {
  const { identity, weekly, points, moduleId, weekId, scrollPositions } = useReferenceStudio();
  const location = useLocation(), navigate = useNavigate();
  const week = studioSelectedWeek(weekly.real);
  const activityId = new URLSearchParams(location.search).get('activity') ?? undefined;
  const ready = !!week && !!weekly.real?.selectedWeek && !weekly.loadError && weekMatches(week, moduleId, weekId);
  const selection = ready ? { moduleId: week.moduleId, weekId: studentWeekId(week), ...(activityId ? { activityId } : {}) } : null;
  const guidance = useScreenGuidance();
  // Conversation state belongs to this learning context, outside the panel
  // section that mounts/unmounts when visibility changes.
  const chat = useStudioChat(identity ?? { kind: '', id: '' }, selection, (text, previous) =>
    platformGuidance(text, ready ? week : null, ready ? weekly.real?.selectedWeek ?? null : null, points.data, activityId, previous), text => {
      const reply = guidance.request(text);
      if (!reply) return null;
      const fallback = platformGuidance(text, ready ? week : null, ready ? weekly.real?.selectedWeek ?? null : null, points.data, activityId);
      return { ...reply, actions: fallback?.actions ?? [] };
    });
  const highlightCleanup = useGuidanceHighlight(guidance);
  const [draft, setDraft] = useState('');
  const [navigationError, setNavigationError] = useState('');
  const input = useRef<HTMLTextAreaElement>(null), launcher = useRef<HTMLButtonElement>(null), log = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    input.current?.focus();
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      onOpen(false); requestAnimationFrame(() => launcher.current?.focus());
    };
    document.addEventListener('keydown', escape);
    return () => document.removeEventListener('keydown', escape);
  }, [open, onOpen]);
  useEffect(() => { if (log.current) log.current.scrollTop = log.current.scrollHeight; }, [open, chat.messages, chat.pending]);
  const dismiss = () => {
    onOpen(false); requestAnimationFrame(() => launcher.current?.focus());
  };
  const actionRequest = useRef(0);
  useEffect(() => () => { actionRequest.current += 1; }, []);
  const navigateAction = async (action: AIAction) => {
    if (ready && week && identity && action.moduleId === week.moduleId && action.weekId !== studentWeekId(week)) {
      if (activityId) {
        setNavigationError('Use the current activity’s Back or Close control first. Your open work has been kept.'); return;
      }
      const target = weekly.real?.weeks.find(w => w.moduleId === action.moduleId && studentWeekId(w) === action.weekId);
      if (!target) { setNavigationError('This source week is no longer available.'); return; }
      const request = ++actionRequest.current;
      setNavigationError('Checking the source week…');
      try {
        const plan = await studioWeekResource(action.weekId).fetch(identity.kind, identity.id,
          { moduleId: action.moduleId, preferCurrent: false, revalidate: true });
        if (request !== actionRequest.current) return;
        const verified = studioSelectedWeek(plan);
        const href = verified && plan.selectedWeek && verified.weekId === target.weekId
          ? aiDestination(action, verified, plan.selectedWeek, points.data) : null;
        if (!href) { setNavigationError('This source is no longer available in the requested week.'); return; }
        setNavigationError(''); dismiss(); navigate(href);
      } catch {
        if (request === actionRequest.current) setNavigationError('The source week could not be verified. Please retry.');
      }
      return;
    }
    const selected = weekly.real?.selectedWeek;
    const href = ready && week && selected ? aiDestination(action, week, selected, points.data) : null;
    if (!href || !week || !selected) { setNavigationError('This destination is no longer available in your selected week. Ask again after the week finishes loading.'); return; }
    if (activityId && (action.kind !== 'activity' || action.componentId !== activityId)) {
      // Activity engines own unsaved-answer confirmation and timing teardown.
      // Never bypass their Close/Back controls with an assistant route change.
      setNavigationError('Use the current activity’s Back or Close control to return to your week before opening another destination. Your open work has been kept.');
      return;
    }
    if (action.kind === 'point') {
      // Studio restores saved scroll before considering a hash. A deliberate
      // Point jump must take precedence, including when leaving Reading Room.
      delete scrollPositions.current[week.id];
      dismiss(); navigate(href);
      const pointId = decodeURIComponent(href.slice(href.indexOf('#') + 1));
      requestAnimationFrame(() => document.getElementById(pointId)?.scrollIntoView({ behavior: 'smooth' }));
      return;
    }
    const current = selected.activities.find(a => a.id === activityId);
    const reading = current && (referenceActivity(current).type === 'reading' || isReadingRoomAudio(referenceActivity(current)));
    if (!reading) scrollPositions.current[week.id] = window.scrollY;
    const next = selected.activities.find(a => a.id === action.componentId);
    dismiss(); navigate(href);
    if (action.kind === 'activity' && next && (referenceActivity(next).type === 'reading' || isReadingRoomAudio(referenceActivity(next)))) window.scrollTo({ top: 0 });
  };
  const moduleTitle = weekly.real?.modules.find(m => m.id === week?.moduleId)?.title;
  const navigateWorkspace = (id: IntelligenceDestination) => {
    if (activityId) { setNavigationError('Use the current activity’s Back or Close control first. Your open work has been kept.'); return; }
    const href = identity && intelligenceDestination(id, identity);
    if (!href) { setNavigationError('This destination could not be verified.'); return; }
    dismiss(); navigate(href);
  };
  const showControl = (id: string) => {
    if (activityId && ['module-week-navigation', 'monthly-submission', 'book-mcm', 'weekly-certificate', 'weekly-essentials'].includes(id)) {
      setNavigationError('Use the current activity’s Back or Close control first. Your open work has been kept.'); return;
    }
    const target = platformControl(id);
    if (!target) { setNavigationError('This control is not available on the current screen. Follow the platform steps or return to your selected week.'); return; }
    highlightCleanup.current?.();
    // Close the chat before starting the scroll. Focusing and removing the
    // clicked chat control during an active smooth scroll can cancel it.
    onOpen(false);
    highlightCleanup.current = highlightGuidanceTarget(target, 'smooth');
  };
  const showGuidance = (id: string) => {
    const registered = guidance.active?.actions.find(action => action.target === id && action.enabled !== false);
    const target = registered && guidanceTarget(id);
    if (!target) { setNavigationError('This control is no longer available. Check the current screen and try again.'); return; }
    setNavigationError(''); highlightCleanup.current?.();
    onOpen(false);
    highlightCleanup.current = highlightGuidanceTarget(target);
  };
  // Native modal dialogs make the body inert. Keep the assistant inside the registered dialog.
  const portalHost = guidance.currentScreen?.host ? guidanceTarget(guidance.currentScreen.host) : null;
  return createPortal(<div className="studio-lovable studio-ai-root">
    {!open && guidance.context?.workflow && <div className="studio-ai-guide"><ScreenGuidance compact onShow={showGuidance} /></div>}
    <button ref={launcher} hidden={open} type="button" className="studio-ai-launcher flex items-center justify-center rounded-full bg-primary p-3 text-primary-foreground shadow-lg"
      aria-label="Ask Studio AI" aria-expanded={open} aria-controls="studio-ai-panel" onClick={() => onOpen(true)}><img src={studioAgentLogo} alt="" width={48} height={48} className="h-12 w-12 shrink-0 rounded-full bg-white object-contain" /></button>
    {open && <section id="studio-ai-panel" role="dialog" aria-modal="false" aria-label="Studio AI conversation" className="studio-ai-panel flex flex-col overflow-hidden rounded-2xl border border-border bg-background shadow-2xl"
      onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); dismiss(); } }}>
      <header className="flex items-center gap-3 border-b border-border bg-primary px-5 py-4 text-primary-foreground">
        <img src={studioAgentLogo} alt="" width={56} height={56} className="h-14 w-14 shrink-0 rounded-xl bg-white object-contain" />
        <div className="min-w-0 flex-1"><h2 className="font-display text-xl">Studio AI</h2><p className="text-xs opacity-80">Your learning companion</p></div>
        <button type="button" className="rounded-full p-2 hover:bg-white/10" aria-label="Minimize Studio AI" onClick={() => dismiss()}><Minus size={18} /></button>
        <button type="button" className="rounded-full p-2 hover:bg-white/10" aria-label="Close Studio AI" onClick={() => dismiss()}><X size={18} /></button>
      </header>
      <div className="flex items-center gap-3 border-b border-border px-5 py-3">
        <div className="min-w-0 flex-1"><p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Selected learning context</p>
          <p className="truncate text-sm font-semibold">{ready ? moduleTitle : 'Choose an assigned learning week'}</p>
          {ready && <p className="truncate text-xs text-muted-foreground">{week.title}{activityId ? ' · Activity open' : ''}</p>}</div>
        <button type="button" className="rounded-full p-2 text-muted-foreground hover:bg-muted" aria-label="Clear conversation" onClick={() => { chat.clear(); guidance.context?.stop(); setNavigationError(''); }}><Trash2 size={17} /></button>
      </div>
      <div ref={log} role="log" aria-label="Conversation" aria-live="polite" aria-relevant="additions" className="studio-ai-log min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
        <ScreenGuidance onShow={showGuidance} />
        {!chat.messages.length && <><div className="rounded-2xl border border-border bg-card p-4"><img src={studioAgentLogo} alt="KBC Agent" width={80} height={80} className="mb-3 h-20 w-20 rounded-xl bg-white object-contain" />
          <h3 className="font-display text-2xl">A little guidance,<br />right when you need it.</h3><p className="mt-3 text-sm leading-relaxed text-muted-foreground">Explore your selected week, find an activity or decide what to study next.</p></div>
          <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Try asking</p>
          <div className="flex flex-wrap gap-2">{suggestions.map(text => <button type="button" key={text} className="rounded-xl border border-border bg-card px-3 py-2 text-left text-sm hover:border-primary disabled:opacity-50" onClick={() => void chat.send(text)}>{text}</button>)}</div></>}
        {chat.messages.map(message => <article key={message.id} aria-label={message.role === 'user' ? 'Your message' : 'Studio AI response'}
          className={message.role === 'user' ? 'ml-8 rounded-2xl bg-primary p-4 text-sm text-primary-foreground' : 'mr-3 rounded-2xl border border-border bg-card p-4 text-sm'}>
          <p className="mb-2 text-xs font-semibold opacity-70">{message.role === 'user' ? 'You' : 'Studio AI'}</p>
          {message.role === 'assistant' ? <ResponseContent content={message.content || (chat.pending ? 'Finding your learning context…' : 'No answer received.')}
            blocks={message.incomplete ? undefined : message.blocks} /> : <p className="whitespace-pre-wrap break-words leading-relaxed">{message.content}</p>}
          {!message.incomplete && message.actions?.map((action, index) => <button type="button" key={index} className="mt-3 flex items-center gap-2 rounded-lg border border-primary/25 px-3 py-2 text-left font-semibold text-primary" onClick={() => navigateAction(action)}>{action.label}<ArrowUpRight size={16} className="shrink-0" /></button>)}
          {!message.incomplete && message.destinations?.map(id => <button type="button" key={id} className="mt-3 flex items-center gap-2 rounded-lg border border-primary/25 px-3 py-2 text-left font-semibold text-primary" onClick={() => navigateWorkspace(id)}>Open {destinationLabel(id)}<ArrowUpRight size={16} /></button>)}
          {!message.incomplete && message.controls?.map(id => <button key={id} type="button" className="mt-3 block rounded-lg border border-primary/25 px-3 py-2 text-left font-semibold text-primary" onClick={() => showControl(id)}>Show {platformCapabilities.find(f => f.id === id)?.title}</button>)}
          {!message.incomplete && !!message.sources?.length && <div aria-label="Sources" className="mt-3 space-y-2 border-t border-border pt-3">
            {message.sources.map(source => <div key={source.id} className="rounded-xl border border-border bg-background p-3">
              <p className="text-xs font-semibold text-primary">[{source.id}] {source.title}</p>
              <p className="mt-1 text-xs text-muted-foreground">{source.pointTitle
                ? `${source.pointNumber ? `Learning Point ${source.pointNumber} · ` : ''}${source.pointTitle}` : 'Selected week'}{` · ${source.reference}`}</p>
              <button type="button" className="mt-2 flex items-center gap-1 text-xs font-semibold text-primary underline" onClick={() => navigateAction(source.action)}
                aria-label={`Open Resource: ${source.title}`}>Open Resource<ArrowUpRight size={14} /></button>
            </div>)}
          </div>}
          {message.incomplete && !chat.pending && message.content && <p className="mt-2 text-xs text-muted-foreground">Incomplete answer</p>}
        </article>)}
        {chat.pending && <p role="status" className="text-xs text-muted-foreground">{chat.status || 'Studio AI is thinking…'}</p>}
        {(chat.error || navigationError) && <div role="alert" className="rounded-xl border border-destructive/30 bg-card p-3 text-sm"><p>{navigationError || chat.error}</p>
          {chat.error && <button type="button" className="mt-2 font-semibold underline" onClick={() => void chat.retry()}>Retry question</button>}</div>}
      </div>
      <form className="border-t border-border bg-card p-4" onSubmit={event => { event.preventDefault(); if (draft.trim()) { void chat.send(draft); setDraft(''); } }}>
        <label htmlFor="studio-ai-message" className="sr-only">Message Studio AI</label>
        <div className="flex items-end gap-2 rounded-xl border border-border bg-background p-2 focus-within:border-primary">
          <textarea ref={input} id="studio-ai-message" rows={2} maxLength={3000} value={draft} onChange={event => setDraft(event.target.value)}
            disabled={chat.pending} placeholder={ready ? 'Ask about your learning…' : 'Ask how Studio works…'}
            className="min-w-0 flex-1 resize-none bg-transparent px-2 py-1 text-sm outline-none disabled:opacity-60" />
          {chat.pending ? <button type="button" className="rounded-lg border border-border px-3 py-2 text-sm" onClick={chat.stop}>Stop</button>
            : <button type="submit" disabled={!draft.trim()} aria-label="Send message" className="rounded-lg bg-primary p-3 text-primary-foreground disabled:opacity-40"><Send size={17} /></button>}
        </div><p className="mt-2 text-center text-xs text-muted-foreground">AI can make mistakes. Chat is temporary. Avoid personal details.</p>
      </form>
    </section>}
  </div>, portalHost ?? document.body);
}
