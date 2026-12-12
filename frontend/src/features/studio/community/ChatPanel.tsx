import { useEffect, useRef, useState } from 'react';
import { Send, Flag, MessageCircle } from 'lucide-react';
import { communityRequest, CommunityError, type CommunityBootstrap, type CommunityMessage, type CommunityProfile, type Conversation, type MessagePage } from './api';
import { useCommunityState } from './context';
import { actionClass, secondaryClass, Avatar } from './ProfileEditor';

export function ChatPanel({ conversation, data, members, refresh, onRead }: { conversation: Conversation; data: CommunityBootstrap; members: CommunityProfile[]; refresh: () => Promise<void>; onRead: (id: string) => void }) {
  const { state, setState } = useCommunityState();
  const draft = state.drafts[conversation.id];
  const [messages, setMessages] = useState<CommunityMessage[]>([]);
  const [older, setOlder] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [sending, setSending] = useState(false);
  const [reporting, setReporting] = useState<string | null>(null);
  const [reason, setReason] = useState('');
  const [notice, setNotice] = useState('');
  const [retry, setRetry] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const oldest = useRef<string | null>(null);
  const lastRead = useRef<string | null>(null);
  const base = `conversations/${conversation.id}/`;
  useEffect(() => {
    const controller = new AbortController(); let timer: number; let first = true;
    async function load() {
      if (document.hidden) { timer = window.setTimeout(load, 8000); return; }
      try {
        let page = await communityRequest<MessagePage>(`${base}messages/${oldest.current ? `?after=${BigInt(oldest.current)-1n}` : ''}`, { signal: controller.signal });
        const fresh = [...page.messages];
        const nextBefore = page.nextBefore;
        // Catch up every page, including bursts exceeding one response window.
        // Re-read visible history so moderator removals replace cached text.
        while (page.nextAfter && !controller.signal.aborted) {
          page = await communityRequest<MessagePage>(`${base}messages/?after=${page.nextAfter}`, { signal: controller.signal });
          fresh.push(...page.messages);
        }
        if (controller.signal.aborted) return;
        // Refresh the whole visible recent window; historical pages remain
        // available through keyset pagination, with no append-only duplicates.
        setMessages(previous => [...previous.filter(m => !fresh.some(n => n.id === m.id)), ...fresh].sort((a,b) => BigInt(a.id)<BigInt(b.id)?-1:1));
        if (first) { if (!oldest.current) setOlder(nextBefore); first = false; }
        if (fresh.length && (!oldest.current || BigInt(fresh[0].id)<BigInt(oldest.current))) oldest.current = fresh[0].id;
        setError('');
        const last = fresh.at(-1);
        if (last && last.id !== lastRead.current && !document.hidden) {
          await communityRequest(`${base}read/`, { data: { messageId: last.id }, csrf: data.csrfToken, signal: controller.signal });
          lastRead.current = last.id; onRead(conversation.id);
        }
      } catch (e) {
        if (controller.signal.aborted) return;
        if (e instanceof CommunityError && [401,403,409].includes(e.status)) { setMessages([]); void refresh(); }
        setError(e instanceof Error ? e.message : 'Messages could not load.');
      } finally { if (!controller.signal.aborted) { setLoading(false); timer = window.setTimeout(load, 8000); } }
    }
    void load(); return () => { controller.abort(); window.clearTimeout(timer); };
  }, [base, conversation.id, data.csrfToken, refresh, retry, onRead]);
  async function loadOlder() {
    if (!older) return; setLoading(true);
    try { const page = await communityRequest<MessagePage>(`${base}messages/?before=${older}`); setMessages(previous => [...page.messages, ...previous.filter(m => !page.messages.some(n => n.id === m.id))]); setOlder(page.nextBefore); if (page.messages.length) oldest.current=page.messages[0].id; }
    catch (e) { setError(e instanceof Error ? e.message : 'History could not load.'); }
    finally { setLoading(false); }
  }
  async function send() {
    if (!draft?.body.trim() || sending) return; setSending(true); setError('');
    try {
      const message = await communityRequest<CommunityMessage>(`${base}messages/`, { data: { body: draft.body, clientId: draft.nonce }, csrf: data.csrfToken });
      setMessages(rows => [...rows.filter(m => m.id !== message.id), message]);
      setState(s => ({ ...s, drafts: { ...s.drafts, [conversation.id]: { body: '', nonce: crypto.randomUUID() } } }));
      window.setTimeout(() => list.current?.scrollTo({ top: list.current.scrollHeight, behavior: 'smooth' }), 0);
      void refresh();
    } catch (e) { setError(e instanceof Error ? e.message : 'Message not sent. Your draft is preserved.'); }
    finally { setSending(false); }
  }
  async function submitReport() {
    try { await communityRequest(`${base}messages/${reporting}/report/`, { data: { reason }, csrf: data.csrfToken }); setReporting(null); setReason(''); setNotice('Report sent to the college moderation team.'); }
    catch (e) { setError(e instanceof Error ? e.message : 'Report could not be sent.'); }
  }
  return <section className="overflow-hidden rounded-2xl border border-[#d4e2d9] bg-white">
    <div className="flex items-center gap-3 border-b border-[#d4e2d9] bg-[#f4f8f5] p-5"><MessageCircle size={23} className="text-[#145849]" /><div><h2 className="text-lg font-semibold">{conversation.kind === 'group' ? 'Group Chat' : conversation.peer?.displayName}</h2><p className="text-xs text-[#53685c]">{conversation.kind === 'group' ? 'A space to learn and support each other' : 'Private · only the two of you and authorized review of reported messages'}</p></div></div>
    {error && <div role="alert" className="m-4 rounded-xl bg-red-50 p-3 text-sm text-red-800">{error} <button className="ml-2 underline" onClick={() => setRetry(n=>n+1)}>Retry</button></div>}
    {notice && <p role="status" className="m-4 text-sm text-[#145849]">{notice}</p>}
    <div ref={list} aria-label="Message history" className="max-h-[52vh] min-h-60 space-y-5 overflow-y-auto p-4 sm:p-6">
      {older && <button disabled={loading} className={secondaryClass} onClick={() => void loadOlder()}>Load older messages</button>}
      {loading && !messages.length && <p role="status">Loading messages…</p>}
      {!loading && !messages.length && !error && <div className="py-12 text-center text-[#53685c]"><MessageCircle className="mx-auto mb-3" /><p>No messages yet. Start a thoughtful conversation.</p></div>}
      {messages.map(message => { const sender = members.find(m=>m.id===message.senderId) || { id: message.senderId, displayName: message.senderName, photoUrl: null }; return <article key={message.id} className="flex items-start gap-3"><Avatar profile={sender} /><div className="min-w-0 flex-1"><div className="flex flex-wrap items-baseline gap-x-3"><span className="text-sm font-semibold">{message.senderName}{message.senderId===data.profile.id && ' (you)'}</span><time dateTime={message.createdAt} className="text-xs text-[#65776b]">{new Intl.DateTimeFormat('en-GB', { timeZone:'Europe/London', dateStyle:'medium', timeStyle:'short' }).format(new Date(message.createdAt))}</time></div><p className="mt-1 whitespace-pre-wrap break-words rounded-2xl bg-[#f0f6f2] p-3 text-sm [overflow-wrap:anywhere]">{message.hidden ? 'This message was removed by a moderator.' : message.body}</p>{!message.hidden && message.senderId!==data.profile.id && <button className="mt-1 inline-flex min-h-8 items-center gap-1 text-xs text-[#65776b]" aria-label={`Report message from ${message.senderName}`} onClick={()=>{setReporting(message.id);setReason('');}}><Flag size={12} />Report</button>}</div></article>; })}
    </div>
    {reporting && <form className="m-4 space-y-3 rounded-xl border border-[#d4e2d9] p-4" onSubmit={e=>{e.preventDefault();void submitReport();}}><label className="block text-sm">Reason for reporting<textarea required maxLength={500} value={reason} onChange={e=>setReason(e.target.value)} className="mt-2 block w-full rounded-lg border p-2" /></label><button className={actionClass}>Send report</button><button type="button" className={`${secondaryClass} ml-2`} onClick={()=>setReporting(null)}>Cancel</button></form>}
    <form onSubmit={e=>{e.preventDefault();void send();}} className="flex flex-col gap-3 border-t border-[#d4e2d9] p-4 sm:flex-row sm:items-end"><label className="min-w-0 flex-1"><span className="sr-only">Message</span><textarea disabled={sending} placeholder="Share an idea or ask a question…" aria-label="Message" rows={2} maxLength={4000} value={draft?.body || ''} onChange={e=>setState(s=>({...s,drafts:{...s.drafts,[conversation.id]:{ body:e.target.value,nonce:crypto.randomUUID() }}}))} className="block w-full resize-y rounded-xl border border-[#ccdcd1] bg-[#fbfdfb] p-3 text-sm" /><span className="text-xs text-[#65776b]">{draft?.body.length || 0}/4000 · Times shown in UK time</span></label><button disabled={sending || !draft?.body.trim()} className={actionClass}><Send size={16} />{sending ? 'Sending…' : 'Send message'}</button></form>
  </section>;
}
