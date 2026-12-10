import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { MessageCircle, Users, ArrowRight, UserRound, Home, MessagesSquare } from 'lucide-react';
import { useAuth } from '@/hooks/useAuth';
import { communityRequest, CommunityError, type CommunityBootstrap, type CommunityProfile, type Conversation } from './api';
import { emptyCommunityState, useCommunityState, type CommunityTab } from './context';
import { ProfileEditor, Avatar, actionClass, secondaryClass } from './ProfileEditor';
import { ChatPanel } from './ChatPanel';

export default function StudioCommunityPage() {
  const { auth } = useAuth();
  const { learnerId } = useParams();
  if (auth.account?.role !== 'learner' || learnerId) return <section className="rounded-2xl border bg-white p-6"><h1 className="text-xl font-semibold">Community is private to learners</h1><p className="mt-2">Sign in with your own learner account to join your assigned group.</p></section>;
  return <CommunityExperience key={auth.account.id} />;
}

function CommunityExperience() {
  const { state, setState } = useCommunityState();
  const [data, setData] = useState<CommunityBootstrap | null>(null);
  const [members, setMembers] = useState<CommunityProfile[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [error, setError] = useState('');
  const [actionError, setActionError] = useState('');
  const [opening, setOpening] = useState(false);
  const [retry, setRetry] = useState(0);
  const [search, setSearch] = useState('');
  const mounted = useRef(true);
  const inFlight = useRef<Promise<void> | null>(null);
  const controller = useRef<AbortController | null>(null);
  const onRead = useCallback((id: string) => setConversations(rows=>rows.map(row=>row.id===id?{...row,unread:0}:row)), []);
  const refresh = useCallback((): Promise<void> => {
    if (inFlight.current) return inFlight.current;
    const request = new AbortController(); controller.current = request;
    const work = async () => {
      try {
        const next = await communityRequest<CommunityBootstrap>('', { signal: request.signal });
        const [people, threads] = next.joined ? await Promise.all([
          communityRequest<{ members: CommunityProfile[] }>('members/', { signal: request.signal }),
          communityRequest<{ conversations: Conversation[] }>('conversations/', { signal: request.signal }),
        ]) : [{ members: [] }, { conversations: [] }];
        if (!mounted.current || request.signal.aborted) return;
        const placement = [next.community.programmeId, next.community.cohortId, next.community.groupId].join(':');
        setState(s=>s.placement===placement ? s : {...emptyCommunityState,placement});
        setData(previous=>({...next, csrfToken:previous?.csrfToken || next.csrfToken})); setMembers(people.members); setConversations(threads.conversations); setError('');
      } catch (e) {
        if (!mounted.current || request.signal.aborted) return;
        setData(null); setMembers([]); setConversations([]);
        if (e instanceof CommunityError && [401, 403, 409].includes(e.status)) setState(emptyCommunityState);
        setError(e instanceof Error ? e.message : 'Community could not load. Please try again.');
      } finally { if (controller.current === request) inFlight.current = null; }
    };
    inFlight.current = work(); return inFlight.current;
  }, [setState]);
  useEffect(() => {
    mounted.current = true;
    void refresh();
    const timer = window.setInterval(()=>{ if (!document.hidden) void refresh(); }, 8000);
    const visible = () => { if (!document.hidden) void refresh(); };
    document.addEventListener('visibilitychange',visible);
    return ()=>{ mounted.current=false; controller.current?.abort(); inFlight.current=null; window.clearInterval(timer); document.removeEventListener('visibilitychange',visible); };
  }, [refresh, retry]);
  async function openPrivate(member: CommunityProfile) {
    if (!data || opening) return; setOpening(true); setActionError('');
    try {
      const row = await communityRequest<Conversation>('conversations/', { data:{ memberId:member.id }, csrf:data.csrfToken });
      if (!mounted.current) return;
      setConversations(rows=>[...rows.filter(r=>r.id!==row.id),row]);
      setState(s=>({...s,tab:'private',selected:row.id}));
    } catch (e) { if (mounted.current) setActionError(e instanceof Error ? e.message : 'Conversation could not open.'); }
    finally { if (mounted.current) setOpening(false); }
  }
  if (error) return <section className="rounded-2xl border border-[#d4e2d9] bg-white p-8"><h1 className="text-xl font-semibold">Community unavailable</h1><p role="alert" className="my-4 text-[#53685c]">{error}</p><button className={secondaryClass} onClick={()=>setRetry(n=>n+1)}>Try again</button></section>;
  if (!data) return <p role="status" className="rounded-2xl bg-[#E9F3ED] p-6">Opening your community…</p>;
  if (!data.joined) return <ProfileEditor data={data} onboarding onSaved={refresh} />;
  const changeTab = (tab: CommunityTab) => setState(s=>({...s,tab, selected:tab==='private'?null:s.selected}));
  const group = conversations.find(c=>c.kind==='group');
  const privateThreads = conversations.filter(c=>c.kind==='private');
  const selected = state.tab==='group' ? group : privateThreads.find(c=>c.id===state.selected);
  const unread = privateThreads.reduce((sum,c)=>sum+c.unread,0);
  const tabs = [ ['home','Home',Home,0],['group','Group Chat',MessageCircle,group?.unread || 0],['members','Members',Users,0],['private','Private Messages',MessagesSquare,unread],['profile','My Profile',UserRound,0] ] as const;
  return <div className="mx-auto max-w-6xl space-y-5 text-[#253b32]">
    <header className="flex flex-wrap items-center justify-between gap-5 rounded-3xl border border-[#d4e2d9] bg-[#E9F3ED] p-6 sm:p-8"><div className="min-w-0"><p className="text-xs font-semibold uppercase tracking-[.16em] text-[#426453]">Studio Community</p><h1 className="mt-2 break-words text-3xl font-semibold">{data.community.group}</h1><p className="mt-2 text-sm text-[#53685c]">{data.community.programme} · {data.community.cohort}</p></div><span className="flex items-center gap-2 rounded-full bg-white/80 px-4 py-2 text-sm"><Users size={17}/>{members.length} {members.length===1?'member':'members'}</span></header>
    <nav aria-label="Community sections" className="flex flex-wrap gap-2">{tabs.map(([tab,label,Icon,count])=><button key={tab} aria-current={state.tab===tab?'page':undefined} onClick={()=>changeTab(tab)} className={`${state.tab===tab?actionClass:secondaryClass} !px-4`}><Icon size={16}/>{label}{count>0 && <span className="rounded-full bg-[#dcece2] px-2 text-xs text-[#145849]">{count} unread</span>}</button>)}</nav>
    {actionError && <p role="alert" className="rounded-xl bg-red-50 p-3 text-red-800">{actionError}</p>}
    {state.tab==='home' && <div className="grid gap-5 md:grid-cols-[1.6fr_1fr]"><section className="rounded-2xl border border-[#d4e2d9] bg-white p-6 sm:p-8"><div className="mb-5 flex items-center gap-3"><Avatar profile={data.profile}/><p className="font-semibold">Welcome, {data.profile.displayName}</p></div><h2 className="text-2xl font-semibold">Your group. Your shared journey.</h2><p className="my-4 max-w-lg leading-relaxed text-[#53685c]">A question, a useful discovery, or a little encouragement can make someone’s day. Start with your group chat.</p><button className={actionClass} onClick={()=>changeTab('group')}>Open Group Chat <ArrowRight size={17}/></button><div className="mt-8 border-t border-[#e3ebe5] pt-5"><h3 className="font-semibold">Make this a welcoming space</h3><p className="mt-2 text-sm leading-relaxed text-[#53685c]">Be kind, stay on topic and respect each other’s privacy. Report anything that feels unsafe. Private messages are only available between eligible members of this group.</p></div></section><section className="rounded-2xl border border-[#d4e2d9] bg-[#f4f8f5] p-6"><h2 className="mb-5 text-lg font-semibold">Meet your group</h2><div className="space-y-4">{members.slice(0,5).map(member=><div key={member.id} className="flex items-center gap-3"><Avatar profile={member}/><span className="break-words text-sm font-medium">{member.displayName}{member.id===data.profile.id?' (you)':''}</span></div>)}</div><button className={`${secondaryClass} mt-6 w-full`} onClick={()=>changeTab('members')}>View all members</button></section></div>}
    {state.tab==='members' && <section className="rounded-2xl border border-[#d4e2d9] bg-white p-6"><h2 className="text-xl font-semibold">Group Members</h2><label className="my-5 block text-sm">Find a member<input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search display names" className="mt-2 block min-h-11 w-full rounded-xl border border-[#d4e2d9] px-3 sm:max-w-sm"/></label><div className="grid gap-3 sm:grid-cols-2">{members.filter(m=>m.displayName.toLowerCase().includes(search.toLowerCase())).map(member=><div key={member.id} className="flex flex-wrap items-center gap-3 rounded-2xl border border-[#e3ebe5] p-4"><Avatar profile={member}/><span className="min-w-0 flex-1 break-words font-medium">{member.displayName}</span>{member.id!==data.profile.id?<button disabled={opening} aria-label={`Message ${member.displayName}`} className={secondaryClass} onClick={()=>void openPrivate(member)}>Message<span className="sr-only"> {member.displayName}</span></button>:<span className="text-sm text-[#53685c]">You</span>}</div>)}</div></section>}
    {state.tab==='private' && !selected && <section className="rounded-2xl border border-[#d4e2d9] bg-white p-6"><h2 className="text-xl font-semibold">Private Conversations</h2><p className="my-3 text-sm text-[#53685c]">Continue a conversation or choose someone from your group.</p><div className="my-5 space-y-3">{privateThreads.map(c=><button key={c.id} className="flex w-full items-center gap-3 rounded-xl border border-[#d4e2d9] p-4 text-left hover:bg-[#E9F3ED]" onClick={()=>setState(s=>({...s,selected:c.id}))}>{c.peer && <Avatar profile={c.peer}/>}<span className="flex-1 font-medium">{c.peer?.displayName}</span>{c.unread>0 && <span className="rounded-full bg-[#E9F3ED] px-3 py-1 text-xs">{c.unread} unread</span>}<ArrowRight size={16}/></button>)}{!privateThreads.length && <p className="py-5 text-[#53685c]">No private conversations yet.</p>}</div><button className={secondaryClass} onClick={()=>changeTab('members')}>Browse members</button></section>}
    {(state.tab==='group'||state.tab==='private') && selected && <ChatPanel key={selected.id} conversation={selected} data={data} members={members} refresh={refresh} onRead={onRead}/>}
    {state.tab==='group' && !group && <p role="alert">Your group conversation is unavailable. Please try again.</p>}
    {state.tab==='profile' && <ProfileEditor data={data} onSaved={refresh}/>}
  </div>;
}
