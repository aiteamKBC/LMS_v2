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
const thread = (id: string, extra: Partial<ChatThread>): ChatThread => ({ id, kind: 'group', name: 'x', unread: 0, updatedAt: time, lastMessage: null, canSend: true, seenThrough: 0, muted: false, favourite: false, ...extra });
let server: { threads: ChatThread[]; calls: { call: string; body: any }[]; directory: object; blocks: object[]; open: boolean };
let account = 500;

async function api(url: string, init: RequestInit = {}) {
  const path = url.replace('/learner_api/messaging/', '');
  const body = init.body ? JSON.parse(String(init.body)) : null;
  const reply = (data: unknown, status = 200) => ({ ok: status < 300, status, json: async () => data });
  if (path === 'access/') return reply({ open: server.open, reviewer: false });
  server.calls.push({ call: `${init.method} ${path}`, body });
  if (path === 'directory/') return reply(server.directory);
  if (path === 'threads/' && !body) return reply({ threads: server.threads });
  if (path === 'threads/') {
    const opened = thread(`new-${body.kind}`, { kind: body.kind, recipientId: body.recipientId, groupId: body.groupId, ...(body.kind === 'peer' ? { blockedByMe: false } : {}) });
    server.threads = [...server.threads, opened];
    return reply(opened);
  }
  if (path === 'blocks/' && !body) return reply({ blocks: server.blocks });
  if (path.startsWith('blocks/')) {
    const blocked = init.method === 'POST';
    if (!blocked) server.blocks = [];
    server.threads = server.threads.map(item => (item.kind === 'peer' ? { ...item, blockedByMe: blocked, canSend: !blocked } : item));
    return reply({ blocked });
  }
  if (path.endsWith('/mute/')) return reply({ muted: body.muted });
  if (path.endsWith('/messages/') && body) return reply({ id: 90, body: body.body, deleted: false, images: [], sender: 'Me', senderRole: 'learner', senderPhoto: null, isMine: true, createdAt: time, clientId: body.clientId, replyTo: null, reactions: [], reactionsVersion: 0 }, 201);
  return reply({ messages: [], before: null });
}

beforeEach(() => {
  localStorage.clear();
  server = { open: true, blocks: [{ id: '2', name: 'Amy Classmate' }], calls: [], directory: { me: { name: 'Me', photo: null }, groups: [{ id: 'G1', name: 'Group A', memberCount: 3 }], coach: { id: '9', name: 'Zed Coach' }, people: [{ id: '2', name: 'Amy Classmate' }] },
    threads: [thread('g', { groupId: 'G1', name: 'Group A', unread: 2 })] };
  who.account = { id: account += 1, role: 'learner', access: null };
  Object.assign(live, { handlers: null, starts: 0 });
  vi.stubGlobal('fetch', vi.fn(api));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const show = async () => {
  render(<MemoryRouter initialEntries={['/learner/messages']}><LearnerChatPage /></MemoryRouter>);
  await waitFor(() => expect(live.handlers).not.toBeNull());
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

const choose = (menu: string | RegExp, action: string) => {
  fireEvent.click(screen.getByRole('button', { name: menu }));
  fireEvent.click(within(screen.getByRole('group', { name: menu })).getByRole('button', { name: action }));
};

it('lists the group, the coach, then classmates, and counts unread in the sidebar', async () => {
  await show();
  expect(list().getAllByRole('button').map(row => row.textContent?.match(/Group A|Zed Coach|Amy Classmate/)?.[0])).toEqual(['Group A', 'Zed Coach', 'Amy Classmate']);
  expect(screen.getAllByRole('link', { name: /Messages/ })[0].textContent).toContain('2 unread');
});

it('writes to the coach without naming one, and to a classmate by id', async () => {
  await show();
  await open(/^Zed Coach/);
  fireEvent.click(screen.getByRole('button', { name: 'Options for Zed Coach' }));
  expect(screen.queryByRole('button', { name: 'Block' })).toBeNull();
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
  choose('Options for Amy Classmate', 'Block');
  expect(server.calls.some(({ call }) => call.includes('blocks/'))).toBe(false);
  fireEvent.click(within(screen.getByRole('group', { name: 'Block Amy Classmate?' })).getByRole('button', { name: 'Block' }));
  expect(await screen.findByText(/^You blocked Amy Classmate/)).toBeTruthy();
  expect((screen.getByRole('textbox', { name: /^Message to/ }) as HTMLTextAreaElement).disabled).toBe(true);
  const unblock = within(screen.getByText(/^You blocked/)).getByRole('button', { name: 'Unblock' }) as HTMLButtonElement;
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
  Object.assign(server, { directory: { me: { name: 'Me', photo: null }, groups: [], coach: null, people: [] }, threads: [] });
  render(<MemoryRouter><LearnerChatPage /></MemoryRouter>);
  await waitFor(() => expect(live.handlers).not.toBeNull());
  await act(async () => { live.handlers.onSync(); });
  expect(await screen.findByText('Nobody to message yet')).toBeTruthy();
});

it('stays out of sight for a learner who is not in the trial', async () => {
  server.open = false;
  render(<MemoryRouter initialEntries={['/learner/messages']}><LearnerChatPage /></MemoryRouter>);
  await screen.findByText('Messages are not open yet');
  expect(screen.queryByRole('link', { name: /Messages/ })).toBeNull();
  expect([live.starts, server.calls]).toEqual([0, []]);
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
  choose('Options for Group A', 'Close chat');
  expect(screen.queryByRole('region', { name: /^Conversation with/ })).toBeNull();
  expect(list().getByRole('button', { name: /Group A/ }).getAttribute('aria-current')).toBeNull();
  await open(/Group A/);
  expect((screen.getByRole('textbox', { name: /^Message to/ }) as HTMLTextAreaElement).value).toBe('half written');
});

it('keeps settings on this device, and unblocks from them', async () => {
  await show();
  const openSettings = () => fireEvent.click(screen.getByRole('button', { name: 'Chat settings' }));
  openSettings();
  const panel = within(screen.getByRole('region', { name: 'Chat settings' }));
  fireEvent.click(panel.getByRole('switch', { name: 'Sound' }));
  fireEvent.click(panel.getByRole('button', { name: 'Mint' }));
  fireEvent.click(panel.getByRole('button', { name: 'Large' }));
  fireEvent.click(await panel.findByRole('button', { name: 'Unblock Amy Classmate' }));
  await panel.findByText(/You have not blocked anyone/);
  expect(server.calls.some(({ call }) => call === 'DELETE blocks/2/')).toBe(true);
  fireEvent.click(panel.getByRole('button', { name: 'Back to conversations' }));
  expect(list().getAllByRole('button')).toHaveLength(3);
  expect(document.querySelector('[data-wallpaper="mint"][data-text="large"]')).toBeTruthy();
  expect(JSON.parse(localStorage.getItem(`kbc.chat.settings.${account}`)!)).toEqual({ sound: false, desktop: false, wallpaper: 'mint', textSize: 'large' });
});

it('turns browser notifications on only when the browser allows them', async () => {
  const shown: any[] = [];
  const Fake = Object.assign(function (this: any, title: string, options: object) { Object.assign(this, { title, ...options, close: () => {} }); shown.push(this); }, { permission: 'default', requestPermission: vi.fn(async () => { Fake.permission = 'denied'; return 'denied'; }) });
  vi.stubGlobal('Notification', Fake);
  await show();
  fireEvent.click(screen.getByRole('button', { name: 'Chat settings' }));
  const toggle = () => screen.getByRole('switch', { name: 'Browser notifications' });
  await act(async () => { fireEvent.click(toggle()); });
  expect([toggle().getAttribute('aria-checked'), shown.length]).toEqual(['false', 0]);
  Fake.requestPermission.mockImplementation(async () => { Fake.permission = 'granted'; return 'granted'; });
  await act(async () => { fireEvent.click(toggle()); });
  expect([toggle().getAttribute('aria-checked'), shown[0].title]).toEqual(['true', 'Notifications are on']);

  vi.spyOn(document, 'hasFocus').mockReturnValue(false);
  const arrive = (id: number, threadId = 'g') => live.handlers.onMessage({ type: 'message', threadId, previousId: null,
    message: { id, body: 'Private words', deleted: false, images: [], voice: null, file: null, sender: 'Amy', senderRole: 'learner', senderPhoto: null, isMine: false, createdAt: time, clientId: null, replyTo: null, reactions: [], reactionsVersion: 0 } });
  await act(async () => { arrive(70); });
  await waitFor(() => expect(shown).toHaveLength(2));
  expect(JSON.stringify(shown[1])).not.toMatch(/Private|Amy/);
  await act(async () => { shown[1].onclick(); });
  expect(screen.getByRole('region', { name: 'Conversation with Group A' })).toBeTruthy();
  // The first message of a conversation that was not in the list yet.
  server.threads = [...server.threads, thread('c', { kind: 'coach', name: 'Zed Coach', unread: 1 })];
  await act(async () => { arrive(80, 'c'); });
  await waitFor(() => expect(shown).toHaveLength(3));
  await act(async () => { shown[2].onclick(); });
  expect(screen.getByRole('region', { name: 'Conversation with Zed Coach' })).toBeTruthy();
  fireEvent.click(within(screen.getByRole('region', { name: 'Chat settings' })).getByRole('button', { name: 'Back to conversations' }));
  await open(/^Group A/);

  choose('Options for Group A', 'Mute');
  await act(async () => {});
  expect(server.calls.some(({ call, body }) => call === 'POST threads/g/mute/' && body.muted === true)).toBe(true);
  await act(async () => { arrive(81); await new Promise(resolve => { setTimeout(resolve, 600); }); });
  expect(shown).toHaveLength(3);
  vi.mocked(document.hasFocus).mockRestore();
});
