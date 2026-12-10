import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Link, Route, Routes } from 'react-router-dom';
import StudioCommunityPage from './StudioCommunityPage';
import { StudioCommunityProvider } from './StudioCommunityProvider';
import type { CommunityBootstrap } from './api';

const auth = vi.hoisted(()=>({account:{id:1,role:'learner',displayName:'Alex'}}));
vi.mock('@/hooks/useAuth',()=>({useAuth:()=>({auth})}));
let joined: boolean; let denied: boolean; let failSend: boolean;
let sent: { body:string; clientId:string }[];
let messages: {id:string;senderId:string;senderName:string;body:string;hidden:boolean;createdAt:string;clientId:string}[];
const profile = {id:'1',displayName:'Alex',photoUrl:null};
const peer = {id:'2',displayName:'Sam',photoUrl:null};
const group = {id:'group-chat',kind:'group',peer:null,unread:0};
const privateChat = {id:'private-chat',kind:'private',peer,unread:1};
const view = ()=><MemoryRouter><StudioCommunityProvider><Link to="/">Community route</Link><Link to="/other">Other Studio route</Link><Routes><Route path="/" element={<StudioCommunityPage/>}/><Route path="/other" element={<p>Other page</p>}/></Routes></StudioCommunityProvider></MemoryRouter>;
beforeEach(()=>{
  joined=false;denied=false;failSend=false;sent=[];messages=[];auth.account={id:1,role:'learner',displayName:'Alex'};
  vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL,options?:RequestInit)=>{
    const path=String(input).replace('/learner_api/community/','');
    if(denied)return new Response(JSON.stringify({error:'Your membership has been revoked.'}),{status:403});
    let result:unknown;
    if(path==='')result={csrfToken:'test-csrf',joined,profile:{...profile,id:String(auth.account.id)},community:{id:'c1',programmeId:'p1',cohortId:'co1',groupId:'g1',programme:'Digital Marketing',cohort:'Autumn',group:'Green Group'}} satisfies CommunityBootstrap;
    else if(path==='join/'){joined=true;result={joined:true};}
    else if(path==='members/')result={members:[profile,peer]};
    else if(path==='conversations/')result=options?.method==='POST'?privateChat:{conversations:[group,privateChat]};
    else if(path.endsWith('/read/'))result={readThrough:'1'};
    else if(path.includes('/messages/')){
      if(options?.method==='POST'){
        const data=JSON.parse(String(options.body)) as {body:string;clientId:string};sent.push(data);
        expect(new Headers(options.headers).get('X-CSRFToken')).toBe('test-csrf');
        if(failSend){failSend=false;throw new Error('Network interruption. Please retry.');}
        const message={...data,id:'1',senderId:String(auth.account.id),senderName:'Alex',hidden:false,createdAt:'2026-12-10T10:00:00Z'};messages.push(message);result=message;
      }else result={messages,nextBefore:null};
    }else throw new Error(`Unexpected community request ${path}`);
    return new Response(JSON.stringify(result));
  }));
});
afterEach(()=>{cleanup();vi.unstubAllGlobals();vi.restoreAllMocks();});
describe('Studio Community',()=>{
  it('joins only the server-selected group with explicit profile confirmation',async()=>{
    render(view());await screen.findByText('Better learning, together.');
    expect(screen.getByText('Green Group')).toBeVisible();
    fireEvent.change(screen.getByLabelText('Community display name'),{target:{value:'Alex Morgan'}});
    fireEvent.click(screen.getByRole('button',{name:'Join my group community'}));
    await screen.findByRole('heading',{name:'Your group. Your shared journey.'});
    const calls=vi.mocked(fetch).mock.calls.filter(([url])=>String(url).endsWith('join/'));
    expect(JSON.parse(String(calls[0][1]?.body))).toEqual({displayName:'Alex Morgan'});
  });
  it('retries a failed send with the same idempotency key and renders text safely',async()=>{
    joined=true;render(view());fireEvent.click(await screen.findByRole('button',{name:'Open Group Chat'}));
    await screen.findByText('No messages yet. Start a thoughtful conversation.');
    fireEvent.change(screen.getByLabelText('Message'),{target:{value:'<img src=x onerror=alert(1)>'}});failSend=true;
    fireEvent.click(screen.getByRole('button',{name:'Send message'}));await screen.findByText('Network interruption. Please retry.');
    expect(screen.getByLabelText('Message')).toHaveValue('<img src=x onerror=alert(1)>');
    fireEvent.click(screen.getByRole('button',{name:'Send message'}));await screen.findByText('<img src=x onerror=alert(1)>');
    expect(sent).toHaveLength(2);expect(sent[0].clientId).toBe(sent[1].clientId);expect(document.querySelector('img[src="x"]')).toBeNull();
  });
  it('preserves a draft through Studio navigation and clears it on account change',async()=>{
    joined=true;const mounted=render(view());fireEvent.click(await screen.findByRole('button',{name:'Open Group Chat'}));
    fireEvent.change(screen.getByLabelText('Message'),{target:{value:'My unsent idea'}});
    fireEvent.click(screen.getByText('Other Studio route'));await screen.findByText('Other page');
    fireEvent.click(screen.getByText('Community route'));await screen.findByLabelText('Message');
    expect(screen.getByLabelText('Message')).toHaveValue('My unsent idea');
    auth.account={id:2,role:'learner',displayName:'Sam'};mounted.rerender(view());
    fireEvent.click(await screen.findByRole('button',{name:'Open Group Chat'}));
    expect(screen.getByLabelText('Message')).toHaveValue('');
  });
  it('opens a peer conversation from eligible members and displays unread state',async()=>{
    joined=true;render(view());const privateButton=await screen.findByRole('button',{name:/Private Messages/});expect(privateButton).toHaveTextContent('1 unread');
    fireEvent.click(screen.getByRole('button',{name:'Members'}));
    fireEvent.click(screen.getByRole('button',{name:'Message Sam'}));
    await screen.findByText(/Private · only the two/);
    expect(screen.getByRole('heading',{name:'Sam'})).toBeVisible();
  });
  it('removes visible messages after membership refusal',async()=>{
    joined=true;render(view());fireEvent.click(await screen.findByRole('button',{name:'Open Group Chat'}));
    denied=true;fireEvent.click(screen.getByText('Other Studio route'));fireEvent.click(screen.getByText('Community route'));
    await screen.findByRole('heading',{name:'Community unavailable'});expect(screen.queryByLabelText('Message')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent('revoked');
  });
  it('does not request messages for a staff preview',async()=>{
    auth.account={id:3,role:'staff',displayName:'Coach'};render(view());
    await waitFor(()=>expect(screen.getByText('Community is private to learners')).toBeVisible());expect(fetch).not.toHaveBeenCalled();
  });
});
