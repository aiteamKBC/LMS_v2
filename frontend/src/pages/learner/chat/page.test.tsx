import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ChatThread } from '@/api/messaging';
import { Sidebar } from '@/components/feature/Sidebar';
import LearnerChatPage from './page';

const live = vi.hoisted(() => ({ handlers: null as any, starts: 0 }));
const who = vi.hoisted(() => ({ account: {} as any }));
vi.mock('@/lib/featureFlags', async original => ({ ...(await original<object>()), LEARNER_MESSAGING_ENABLED: true }));
vi.mock('@/api/messagingRealtime', () => ({ listenForMessages: (handlers: unknown) => { live.handlers = handlers; live.starts += 1; return () => {}; } }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: who.account, user: null }, canSeeNavItem: () => true, logout: () => {} }) }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({ hasCoachAccess: false, isViewingAsCoach: false }) }));
vi.mock('@/hooks/useToast', () => ({ useToast: () => ({ success: vi.fn(), error: vi.fn() }) }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children, navItems }: any) => <>
  <Sidebar {...{ role: 'learner', look: 'learner', roleLabel: 'Learner', navItems, userName: '', userRole: '', mobileOpen: false, onCloseMobile: () => {} } as any} />{children}</> }));

const time = '2026-12-30T10:00:00+00:00';
const thread = (id: string, extra: Partial<ChatThread>): ChatThread => ({ id, kind: 'group', name: 'x', unread: 0, updatedAt: time, lastMessage: null, canSend: true, seenThrough: 0, ...extra });
let server: { threads: ChatThread[]; calls: { call: string; body: any }[]; directory: object };
let account = 500;

async function api(url: string, init: RequestInit = {}) {
  const path = url.replace('/learner_api/messaging/', '');
  const body = init.body ? JSON.parse(String(init.body)) : null;
  server.calls.push({ call: `${init.method} ${path}`, body });
  const reply = (data: unknown, status = 200) => ({ ok: status < 300, status, json: async () => data });
  if (path === 'directory/') return reply(server.directory);
  if (path === 'threads/' && !body) return reply({ threads: server.threads });
  if (path === 'threads/') {
    const opened = thread(`new-${body.kind}`, { kind: body.kind, recipientId: body.recipientId, groupId: body.groupId, ...(body.kind === 'peer' ? { blockedByMe: false } : {}) });
    server.threads = [...server.threads, opened];
    return reply(opened);
  }
  if (path.startsWith('blocks/')) {
    const blocked = init.method === 'POST';
    server.threads = server.threads.map(item => (item.kind === 'peer' ? { ...item, blockedByMe: blocked, canSend: !blocked } : item));
    return reply({ blocked });
  }
  if (path.endsWith('/messages/') && body) return reply({ id: 90, body: body.body, deleted: false, images: [], sender: 'Me', senderRole: 'learner', isMine: true, createdAt: time, clientId: body.clientId, replyTo: null }, 201);
  return reply({ messages: [], before: null });
}

beforeEach(() => {
  server = { calls: [], directory: { groups: [{ id: 'G1', name: 'Group A', memberCount: 3 }], coach: { id: '9', name: 'Zed Coach' }, people: [{ id: '2', name: 'Amy Classmate' }] },
    threads: [thread('g', { groupId: 'G1', name: 'Group A', unread: 2 })] };
  who.account = { id: account += 1, role: 'learner', access: null };
  Object.assign(live, { handlers: null, starts: 0 });
  vi.stubGlobal('fetch', vi.fn(api));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const show = async () => {
  render(<MemoryRouter initialEntries={['/learner/messages']}><LearnerChatPage /></MemoryRouter>);
  await act(async () => { live.handlers.onStatus('live'); live.handlers.onSync(); });
  await screen.findByRole('list', { name: 'Conversations' });
};
const list = () => within(screen.getByRole('list', { name: 'Conversations' }));
const open = async (name: RegExp) => { fireEvent.click(list().getByRole('button', { name })); await act(async () => {}); };
const send = async (text: string) => {
  const box = screen.getByRole('textbox', { name: /^Message to/ });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await screen.findByText(text);
  await waitFor(() => expect(screen.queryByText('Sending…')).toBeNull());
};
const opened = () => server.calls.filter(({ call }) => call === 'POST threads/').map(({ body }) => body);

it('lists the group, the coach, then classmates, and counts unread in the sidebar', async () => {
  await show();
  expect(list().getAllByRole('button').map(row => row.textContent?.match(/Group A|Zed Coach|Amy Classmate/)?.[0])).toEqual(['Group A', 'Zed Coach', 'Amy Classmate']);
  expect(screen.getAllByRole('link', { name: /Messages/ })[0].textContent).toContain('2 unread');
});

it('writes to the coach without naming one, and to a classmate by id', async () => {
  await show();
  await open(/^Zed Coach/);
  expect(screen.queryByRole('button', { name: /^Block/ })).toBeNull();
  await send('To my coach');
  await open(/^Amy Classmate/);
  await send('To a classmate');
  expect(opened()).toEqual([{ kind: 'coach' }, { kind: 'peer', recipientId: '2' }]);
  // Each reply stayed with its own conversation.
  expect(list().getByRole('button', { name: /^Zed Coach/ }).textContent).toContain('To my coach');
});

it('blocks a classmate after asking, and unblocks', async () => {
  await show();
  await open(/^Amy Classmate/);
  fireEvent.click(screen.getByRole('button', { name: 'Block Amy Classmate' }));
  expect(server.calls.some(({ call }) => call.includes('blocks/'))).toBe(false);
  fireEvent.click(within(screen.getByRole('group', { name: 'Block Amy Classmate?' })).getByRole('button', { name: 'Block' }));
  expect(await screen.findByText('You blocked Amy Classmate. Unblock to send messages.')).toBeTruthy();
  expect((screen.getByRole('textbox', { name: /^Message to/ }) as HTMLTextAreaElement).disabled).toBe(true);
  const unblock = screen.getByRole('button', { name: 'Unblock Amy Classmate' }) as HTMLButtonElement;
  await waitFor(() => expect(unblock.disabled).toBe(false));
  fireEvent.click(unblock);
  await waitFor(() => expect((screen.getByRole('textbox', { name: /^Message to/ }) as HTMLTextAreaElement).disabled).toBe(false));
  expect(server.calls.filter(({ call }) => call.includes('blocks/')).map(({ call }) => call)).toEqual(['POST blocks/', 'DELETE blocks/2/']);
});

it('does not say who blocked whom', async () => {
  server.threads.push(thread('p', { kind: 'peer', recipientId: '2', canSend: false, blockedByMe: false }));
  await show();
  await open(/^Amy Classmate/);
  expect(screen.getByText('Messages cannot be sent in this conversation.')).toBeTruthy();
});

it('works for a learner with no group or coach', async () => {
  Object.assign(server, { directory: { groups: [], coach: null, people: [] }, threads: [] });
  render(<MemoryRouter><LearnerChatPage /></MemoryRouter>);
  await act(async () => { live.handlers.onSync(); });
  expect(await screen.findByText('Nobody to message yet')).toBeTruthy();
});

it('stays private when staff look at a learner workspace', () => {
  who.account = { id: account += 1, role: 'staff', access: 'super-admin' };
  render(<MemoryRouter><LearnerChatPage /></MemoryRouter>);
  expect(screen.getByText('These messages are private')).toBeTruthy();
  expect(screen.queryByRole('link', { name: /Messages/ })).toBeNull();
  expect([live.starts, server.calls.length]).toEqual([0, 0]);
});

it('shows only groups when asked, and closes the open conversation without losing a draft', async () => {
  await show();
  fireEvent.click(screen.getByRole('button', { name: 'Groups' }));
  expect(list().getAllByRole('button')).toHaveLength(1);
  await open(/Group A/);
  fireEvent.change(screen.getByRole('textbox', { name: /^Message to/ }), { target: { value: 'half written' } });
  fireEvent.click(screen.getByRole('button', { name: 'Close conversation' }));
  expect(screen.queryByRole('region', { name: /^Conversation with/ })).toBeNull();
  expect(list().getByRole('button', { name: /Group A/ }).getAttribute('aria-current')).toBeNull();
  await open(/Group A/);
  expect((screen.getByRole('textbox', { name: /^Message to/ }) as HTMLTextAreaElement).value).toBe('half written');
});
