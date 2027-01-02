import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ChatMessage, ChatThread } from '@/api/messaging';
import { CoachSidebar } from '@/components/feature/CoachSidebar';
import { mayAccessRoute } from '@/lib/routeAccess';
import CoachMessagesPage from './page';

const live = vi.hoisted(() => ({ handlers: null as any, starts: 0, stops: 0 }));
const who = vi.hoisted(() => ({ account: { id: 1, access: 'coach' } as any, coach: { hasCoachAccess: true, isViewingAsCoach: false } }));
vi.mock('@/lib/featureFlags', async original => ({ ...(await original<object>()), COACH_MESSAGING_ENABLED: true }));
vi.mock('@/api/messagingRealtime', () => ({ listenForMessages: (handlers: unknown) => { live.handlers = handlers; live.starts += 1; return () => { live.stops += 1; }; } }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: who.account }, canSeeNavItem: () => true }) }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => who.coach }));
vi.mock('@/hooks/useToast', () => ({ useToast: () => ({ success: vi.fn(), error: vi.fn() }) }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children, navItems }: any) => <><CoachSidebar navItems={navItems} userName="" userRole="" mobileOpen={false} onCloseMobile={() => {}} onOpenAccount={() => {}} />{children}</> }));

const at = (minute: number) => `2026-12-29T10:${String(minute).padStart(2, '0')}:00+00:00`;
const message = (id: number, body: string, extra: Partial<ChatMessage> = {}): ChatMessage =>
  ({ id, body, deleted: false, images: [], voice: null, file: null, sender: 'Learner One', senderRole: 'learner', senderPhoto: null, isMine: false, createdAt: at(id % 60), clientId: null, replyTo: null, reactions: [], reactionsVersion: 0, ...extra });
const summary = ({ id, body, deleted, images, voice, file, sender, isMine, createdAt }: ChatMessage) => ({ id, body, deleted, imageCount: images.length, voice, file, sender, isMine, createdAt });

/** A small stand-in for the API. */
let server: { threads: ChatThread[]; messages: Record<string, ChatMessage[]>; fail: string | null; calls: string[]; hold: Promise<void> | null; open: boolean; reviewer: boolean; files: boolean; photos: { me?: string; group?: string } };
let account = 100;

async function api(url: string, init: RequestInit = {}) {
  const path = url.replace('/learner_api/messaging/', '');
  const form = init.body instanceof FormData ? init.body : null;
  const body = form ? Object.fromEntries(form) : init.body ? JSON.parse(String(init.body)) : null;
  const reply = (data: unknown, status = 200) => ({ ok: status < 300, status, json: async () => data });
  if (path === 'access/') return server.fail === path ? reply({ error: 'It broke.' }, 503) : reply({ open: server.open, reviewer: server.reviewer, files: server.files });
  server.calls.push(`${init.method} ${path}`);
  if (server.fail && path.includes(server.fail)) return reply({ error: 'It broke.' }, 503);
  if (path === 'directory/') return reply({ me: { name: 'Coach Me', photo: server.photos.me ?? null }, coach: null, people: [{ id: '1', name: 'Learner One', photo: 'one' }, { id: '2', name: 'Learner Two', photo: null }], groups: [{ id: 'G1', name: 'Group A', memberCount: 3, photo: server.photos.group ?? null }] });
  if (path === 'photo/' || path === 'members/photo/?groupId=G1') {
    const photo = form ? (form.get('photo') as File).name : undefined;
    server.photos[path === 'photo/' ? 'me' : 'group'] = photo;
    return reply({ photo: photo ?? null });
  }
  if (path === 'members/?groupId=G1') return reply({ members: [{ id: '9', name: 'Coach Me', role: 'coach', isMe: true }, { id: '1', name: 'Learner One', role: 'learner', isMe: false }, { id: '7', name: 'Not Mine', role: 'learner', isMe: false }] });
  if (path === 'threads/') {
    if (!body) return reply({ threads: server.threads });
    const opened = { id: 'new', kind: 'coach', name: 'Learner Two', unread: 0, updatedAt: at(1), lastMessage: null, canSend: true, seenThrough: 0, muted: false, favourite: false, recipientId: body.recipientId } as ChatThread;
    server.threads = [...server.threads, opened];
    server.messages.new = [];
    return reply(opened);
  }
  if (init.method === 'DELETE') return reply(message(Number(path.split('/')[1]), '', { deleted: true, isMine: true }));
  const [, id, action, query] = path.match(/^(?:threads|messages)\/([^/]+)\/(\w+)\/(.*)$/)!;
  if (action === 'search') {
    const matches = server.messages[id].filter(item => item.body.toLowerCase().includes(body.text.toLowerCase())).reverse();
    return reply({ messages: matches.map(summary), before: null });
  }
  if (action === 'favourite') return reply({ favourite: body.favourite });
  if (action === 'reaction') return reply({ reactions: body.emoji ? [{ emoji: body.emoji, count: 1, mine: true, names: [] }] : [], reactionsVersion: server.calls.length });
  if (action === 'mute') return reply({ muted: body.muted });
  if (action === 'read') return reply({ readThrough: body.messageId });
  if (action === 'report') return reply({ id: 1 }, 201);
  const all = server.messages[id];
  if (!body) {
    const asked = new URLSearchParams(query);
    const before = Number(asked.get('before')) || Infinity;
    const older = all.filter(item => item.id < before);
    const size = asked.has('through') ? older.filter(item => item.id >= Number(asked.get('through'))).length + 10 : 50;
    const page = older.slice(-size);
    return reply({ messages: page, before: older.length > size ? page[0].id : null });
  }
  await server.hold;
  const existing = all.find(item => item.clientId === body.clientId);
  if (existing) return reply(existing);
  const quoted = all.find(item => item.id === body.replyTo);
  const saved = message(900 + server.calls.length, body.body ?? '', { isMine: true, sender: 'Coach', senderRole: 'coach', clientId: body.clientId,
    images: (form?.getAll('images') ?? []).map((_, index) => ({ id: `p${index}`, width: 40, height: 20 })),
    voice: form?.has('voice') ? { seconds: 3 } : null,
    file: form?.has('file') ? { name: (form.get('file') as File).name, size: 2048 } : null,
    replyTo: quoted ? { id: quoted.id, body: quoted.body, deleted: false, imageCount: 0, voice: quoted.voice, file: quoted.file, sender: quoted.sender, isMine: quoted.isMine } : null });
  all.push(saved);
  return reply(saved, 201);
}

const thread = (id: string, kind: 'group' | 'coach', other: string, unread: number, last: ChatMessage): ChatThread => ({
  id, kind, name: other, unread, updatedAt: last.createdAt, lastMessage: summary(last), canSend: true, seenThrough: 0, muted: false, favourite: false,
  ...(kind === 'group' ? { groupId: other } : { recipientId: other }),
});

beforeEach(() => {
  const group = [message(1, 'Old group text'), message(5, 'Group text')];
  const one = [message(3, 'From learner one')];
  server = { threads: [thread('g', 'group', 'G1', 0, group[1]), thread('one', 'coach', '1', 1, one[0])], messages: { g: group, one }, fail: null, calls: [], hold: null, files: false, photos: {}, open: true, reviewer: false };
  who.account = { id: account += 1, access: 'coach' }; // a new account clears the shared store
  who.coach = { hasCoachAccess: true, isViewingAsCoach: false };
  Object.assign(live, { handlers: null, starts: 0, stops: 0 });
  vi.stubGlobal('fetch', vi.fn(api));
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const show = async (path = '/coach/messages') => {
  render(<MemoryRouter initialEntries={[path]}><CoachMessagesPage /></MemoryRouter>);
  await waitFor(() => expect(live.handlers).not.toBeNull());
  await act(async () => { live.handlers.onStatus('live'); live.handlers.onSync(); });
  await screen.findByRole('list', { name: 'Conversations' });
};
const rows = () => within(screen.getByRole('list', { name: 'Conversations' })).getAllByRole('button').map(row => row.textContent);
const open = async (name: RegExp) => { fireEvent.click(within(screen.getByRole('list', { name: 'Conversations' })).getByRole('button', { name })); await act(async () => {}); };
const write = (text: string) => {
  const box = screen.getByRole('textbox', { name: /^Message to/ });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: 'Enter' });
};
const arrive = (threadId: string, previousId: number | null, item: ChatMessage) => act(async () => live.handlers.onMessage({ type: 'message', threadId, previousId, message: item }));
const badge = () => screen.getAllByRole('link', { name: /Messages/ })[0].textContent;

const choose = (menu: string | RegExp, action: string, index = 0) => {
  fireEvent.click(screen.getAllByRole('button', { name: menu })[index]);
  fireEvent.click(within(screen.getByRole('group', { name: menu })).getByRole('button', { name: action }));
};

it('puts unread first, includes learners with no conversation, and searches', async () => {
  await show();
  expect(rows().map(row => row?.match(/Learner One|Learner Two|Group A/)?.[0])).toEqual(['Learner One', 'Group A', 'Learner Two']);
  expect(badge()).toBe('Messages1 unread');
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'two' } });
  expect(rows()).toHaveLength(1);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'nobody' } });
  expect(screen.getByText(/matches “nobody”/)).toBeTruthy();
});

it('narrows the list to unread or groups and keeps the open one after it is read', async () => {
  await show();
  const names = () => rows().map(row => row?.match(/Learner One|Learner Two|Group A/)?.[0]);
  fireEvent.click(screen.getByRole('button', { name: 'Groups' }));
  expect(names()).toEqual(['Group A']);
  fireEvent.click(screen.getByRole('button', { name: 'Unread' }));
  expect(names()).toEqual(['Learner One']);
  await open(/^Learner One/);
  await waitFor(() => expect(badge()).toBe('Messages'));
  expect(names()).toEqual(['Learner One']);
});

it('names a run of messages once and adds an emoji where the cursor is', async () => {
  server.messages.g = [message(5, 'First'), message(6, 'Second'), message(20, 'Much later')];
  await show();
  await open(/^Group A/);
  const log = within(await screen.findByRole('log'));
  await log.findByText('Second');
  expect(log.getAllByText('Learner One').map(item => item.className === 'sr-only')).toEqual([false, true, false]);
  const box = screen.getByRole<HTMLTextAreaElement>('textbox', { name: /^Message to/ });
  fireEvent.change(box, { target: { value: 'Well done' } });
  box.setSelectionRange(4, 4);
  fireEvent.click(screen.getByRole('button', { name: 'Emoji' }));
  fireEvent.click(screen.getByRole('button', { name: '🎉' }));
  expect(box.value).toBe('Well🎉 done');
  expect(screen.queryByRole('group', { name: 'Choose an emoji' })).toBeNull();
});

it('shows who is in a group and opens a learner from there', async () => {
  await show();
  await open(/^Group A/);
  fireEvent.click(screen.getByRole('button', { name: 'Group · 3 members' }));
  const members = within(await screen.findByRole('list', { name: 'Group members' }));
  expect(members.getAllByRole('listitem').map(item => item.textContent)).toEqual(['CMCoach MeCoach · You', 'LOLearner One', 'NMNot Mine']);
  // Somebody else's learner is listed but cannot be opened.
  expect(members.getAllByRole('button').map(item => item.textContent)).toEqual(['LOLearner One']);
  fireEvent.click(members.getByRole('button'));
  expect(await screen.findByRole('textbox', { name: 'Message to Learner One' })).toBeTruthy();
  expect(screen.queryByRole('list', { name: 'Group members' })).toBeNull();
});

it('marks an opened conversation as read once', async () => {
  await show();
  await open(/^Learner One/);
  expect((await screen.findByRole('log')).textContent).toContain('From learner one');
  await waitFor(() => expect(badge()).toBe('Messages'));
  expect(server.calls.filter(call => call.includes('/read/'))).toEqual(['POST threads/one/read/']);
});

it('shows a live message without asking the server, and counts it once', async () => {
  await show();
  await open(/^Group A/);
  await screen.findByText('Old group text');
  const before = server.calls.length;
  await arrive('one', 3, message(6, 'Second'));
  await arrive('one', 3, message(6, 'Second'));
  expect(badge()).toBe('Messages2 unread');
  expect(server.calls.length).toBe(before);
  await arrive('g', 5, message(7, 'Live in the group'));
  expect(within(screen.getByRole('log')).getByText('Live in the group')).toBeTruthy();
  expect(server.calls.slice(before)).toEqual(['POST threads/g/read/']);
});

it('reloads when a live message shows that one was missed', async () => {
  await show();
  await open(/^Group A/);
  await screen.findByText('Old group text');
  server.messages.g.push(message(8, 'Missed'), message(9, 'After it'));
  await arrive('g', 8, server.messages.g[3]);
  expect(await within(screen.getByRole('log')).findByText('Missed')).toBeTruthy();
});

it('replies to a message, keeps the reply with the draft, and sends it once', async () => {
  await show();
  await open(/^Group A/);
  await screen.findByText('Old group text');
  choose('Options for this message from Learner One', 'Reply');
  const box = () => screen.getByRole('textbox', { name: /^Message to/ });
  fireEvent.change(box(), { target: { value: 'My answer' } });
  // The same text without its quote could mean something else, so both survive a change of conversation.
  await open(/^Learner One/);
  expect(screen.queryByRole('group', { name: 'Replying to' })).toBeNull();
  await open(/^Group A/);
  expect(within(screen.getByRole('group', { name: 'Replying to' })).getByText('Old group text')).toBeTruthy();
  fireEvent.keyDown(box(), { key: 'Enter' });
  expect(screen.queryByRole('group', { name: 'Replying to' })).toBeNull();
  await waitFor(() => expect(screen.queryByText('Sending…')).toBeNull());
  expect(server.messages.g.find(item => item.body === 'My answer')?.replyTo?.id).toBe(1);
  expect(within(screen.getByRole('log')).getByTitle('Go to this message').textContent).toContain('Old group text');
  // The next message is not a reply.
  write('Something else');
  await waitFor(() => expect(server.messages.g.find(item => item.body === 'Something else')?.replyTo).toBeNull());
});

it('cancels a reply with Escape and keeps the text', async () => {
  await show();
  await open(/^Learner One/);
  await screen.findByRole('button', { name: 'Options for this message from Learner One' });
  choose('Options for this message from Learner One', 'Reply');
  const box = screen.getByRole<HTMLTextAreaElement>('textbox', { name: /^Message to/ });
  fireEvent.change(box, { target: { value: 'Keep me' } });
  fireEvent.keyDown(box, { key: 'Escape' });
  expect(screen.queryByRole('group', { name: 'Replying to' })).toBeNull();
  expect(box.value).toBe('Keep me');
});

it('deletes my recent message after asking, and hides one deleted by somebody else', async () => {
  const now = new Date().toISOString();
  const quote = { id: 3, body: 'Their words', deleted: false, imageCount: 0, voice: null, file: null, sender: 'Learner One', isMine: false };
  server.messages.g = [message(2, 'Mine but old', { isMine: true, createdAt: new Date(Date.now() - 61 * 60_000).toISOString() }), message(3, 'Their words', { createdAt: now }),
    message(4, 'Mine and new', { isMine: true, createdAt: now, replyTo: quote })];
  server.threads[0] = { ...server.threads[0], lastMessage: summary(server.messages.g[2]) };
  await show();
  await open(/^Group A/);
  const log = within(await screen.findByRole('log'));
  await log.findByText('Mine and new');
  fireEvent.click(log.getAllByRole('button', { name: 'Options for your message' })[0]);
  expect(within(screen.getByRole('group', { name: 'Options for your message' })).queryByRole('button', { name: 'Delete' })).toBeNull(); // too old
  fireEvent.click(log.getAllByRole('button', { name: 'Options for your message' })[0]);
  choose('Options for your message', 'Delete', 1);
  expect(server.calls.some(call => call.startsWith('DELETE'))).toBe(false);
  fireEvent.click(within(log.getByRole('group', { name: 'Delete this message?' })).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(screen.queryByText('Mine and new')).toBeNull()); // nor in the list
  expect(server.calls).toContain('DELETE messages/4/');
  const before = server.calls.length;
  await arrive('g', 4, message(6, 'A reply', { replyTo: quote }));
  expect(log.getAllByText('Their words')).toHaveLength(2);
  await act(async () => live.handlers.onDeleted({ type: 'deleted', threadId: 'g', messageId: 3 }));
  expect(log.queryByText('Their words')).toBeNull();
  expect(log.getAllByText('This message was deleted')).toHaveLength(3);
  expect(log.getAllByRole('button', { name: 'Options for this message from Learner One' })).toHaveLength(2); // what it said can still be reported
  expect(server.calls.slice(before)).toEqual(['POST threads/g/read/']);
});

it('sends chosen pictures without text, and retries them with the same reference', async () => {
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:test', revokeObjectURL: () => {} }));
  const file = (name: string, type = 'image/png') => new File(['x'], name, { type });
  await show();
  await open(/^Group A/);
  const picker = () => screen.getByLabelText('Choose pictures');
  fireEvent.change(picker(), { target: { files: [file('one.png'), file('two.png'), file('notes.pdf', 'application/pdf')] } });
  const chosen = () => screen.queryByRole('list', { name: 'Pictures to send' });
  expect(within(chosen()!).getAllByRole('img').map(item => item.getAttribute('alt'))).toEqual(['one.png', 'two.png']);
  await open(/^Learner One/);
  expect(chosen()).toBeNull();
  await open(/^Group A/);
  fireEvent.click(screen.getByRole('button', { name: 'Remove picture 1' }));
  server.fail = 'g/messages/';
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  expect(chosen()).toBeNull();
  await screen.findByText(/Not sent. It broke./);
  server.fail = null;
  fireEvent.click(within(screen.getByText(/Not sent/)).getByRole('button', { name: 'Try again' }));
  const picture = await screen.findByRole('button', { name: 'Open picture from you' });
  expect(picture.querySelector('img')?.getAttribute('src')).toBe('/learner_api/messaging/images/p0/?size=small');
  const forms = vi.mocked(fetch).mock.calls.map(([, init]) => init).filter(init => init?.body instanceof FormData);
  expect(forms.map(init => (init!.body as FormData).getAll('images').map(item => (item as File).name))).toEqual([['two.png'], ['two.png']]);
  expect(new Set(forms.map(init => (init!.body as FormData).get('clientId'))).size).toBe(1);
  expect(Object.keys(forms[0]!.headers!)).toEqual(['X-Requested-With']);
  expect(rows().find(row => row?.includes('Group A'))).toContain('📷 Photo');
});

it('sends one document with text, and only where the server allows it', async () => {
  server.files = true;
  await show();
  await open(/^Group A/);
  const choose = (name: string, label = 'Choose a document') => fireEvent.change(screen.getByLabelText(label), { target: { files: [new File(['x'], name)] } });
  choose('run.exe');
  choose('old.doc');
  expect(screen.queryByRole('group', { name: 'Document to send' })).toBeNull();
  choose('Plan.PDF');
  expect(within(screen.getByRole('group', { name: 'Document to send' })).getByText('Plan.PDF')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Attach' }));
  expect((within(screen.getByRole('group', { name: 'Attach' })).getByRole('button', { name: 'Photos' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText('Message to Group A'), { target: { value: 'Please read' } });
  server.fail = 'threads/g/messages/';
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  await screen.findByText(/^Not sent/);
  server.fail = null;
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  const card = await screen.findByRole('link', { name: 'Download Plan.PDF, 2 KB' });
  expect(card.getAttribute('href')).toMatch(/^\/learner_api\/messaging\/messages\/\d+\/file\/$/);
  expect(screen.getByText(/📄 Please read/)).toBeTruthy();
  const forms = vi.mocked(fetch).mock.calls.map(([, init]) => init?.body).filter(body => body instanceof FormData);
  expect(forms.map(form => [...form.keys()])).toEqual([['body', 'clientId', 'file'], ['body', 'clientId', 'file']]);
  expect(forms[0].get('clientId')).toBe(forms[1].get('clientId'));
});

it('changes and removes the coach and group photos, and falls back to initials', async () => {
  await show();
  const sources = () => [...document.querySelectorAll('img')].map(image => image.getAttribute('src')).filter(source => source?.includes('/photos/'));
  const at = (id: string) => `/learner_api/messaging/photos/${id}/`;
  expect(sources()).toEqual([at('one')]);
  fireEvent.error(document.querySelector('img[src*="/photos/"]')!);
  expect(sources()).toEqual([]);

  fireEvent.click(screen.getByRole('button', { name: 'Chat settings' }));
  fireEvent.change(screen.getByLabelText('Choose your photo'), { target: { files: [new File(['x'], 'mine', { type: 'image/png' })] } });
  await waitFor(() => expect(sources()).toEqual([at('mine')]));
  fireEvent.click(await screen.findByRole('button', { name: 'Remove' }));
  await waitFor(() => expect(sources()).toEqual([]));
  fireEvent.click(screen.getByRole('button', { name: 'Back to conversations' }));

  await open(/^Group A/);
  fireEvent.change(screen.getByLabelText('Choose a group photo'), { target: { files: [new File(['x'], 'team', { type: 'image/png' })] } });
  await waitFor(() => expect(sources()).toContain(at('team')));
  fireEvent.click(screen.getByRole('button', { name: 'Options for Group A' }));
  fireEvent.click(screen.getByRole('button', { name: 'Remove group photo' }));
  await waitFor(() => expect(sources()).not.toContain(at('team')));
  await open(/^Learner Two/);
  expect(screen.queryByLabelText('Choose a group photo')).toBeNull();
});

it('records a voice message, sends it once, and releases the microphone', async () => {
  const track = { stop: vi.fn() };
  class Recorder {
    state = 'inactive'; mimeType = 'audio/webm'; ondataavailable: any; onstop: any; stream: any;
    constructor(stream: any) { this.stream = stream; }
    start() { this.state = 'recording'; }
    stop() { this.state = 'inactive'; window.setTimeout(() => { this.ondataavailable({ data: new Blob(['sound']) }); this.onstop(); }); }
  }
  vi.stubGlobal('MediaRecorder', Recorder);
  const ask = vi.fn(async () => ({ getTracks: () => [track] }));
  vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { mediaDevices: { getUserMedia: ask } }));
  const record = async (seconds: number) => {
    fireEvent.click(screen.getByRole('button', { name: 'Record a voice message' }));
    await screen.findByText(/^Recording…/);
    const now = Date.now();
    vi.spyOn(Date, 'now').mockReturnValue(now + seconds * 1000);
  };
  await show();
  await open(/^Group A/);
  await record(3);
  fireEvent.click(screen.getByRole('button', { name: 'Discard recording' }));
  expect(track.stop).toHaveBeenCalledTimes(1);
  expect(server.calls.some(call => call === 'POST threads/g/messages/')).toBe(false);
  vi.mocked(Date.now).mockRestore();
  await record(3);
  server.fail = 'g/messages/';
  fireEvent.click(screen.getByRole('button', { name: 'Send voice message' }));
  vi.mocked(Date.now).mockRestore();
  await screen.findByText(/Not sent. It broke./);
  expect(track.stop).toHaveBeenCalledTimes(2);
  expect(screen.getByText('🎤 Voice message (0:03)')).toBeTruthy();
  server.fail = null;
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  await screen.findByRole('group', { name: 'Voice message from you, 0:03' });
  const forms = vi.mocked(fetch).mock.calls.map(([, init]) => init?.body).filter(body => body instanceof FormData);
  expect(forms.map(form => [...form.keys()])).toEqual([['clientId', 'voice'], ['clientId', 'voice']]);
  expect(forms[0].get('clientId')).toBe(forms[1].get('clientId'));
  expect(rows().find(row => row?.includes('Group A'))).toContain('🎤 Voice message (0:03)');
  fireEvent.change(screen.getByRole('textbox', { name: /^Message to/ }), { target: { value: 'text' } });
  expect(screen.queryByRole('button', { name: 'Record a voice message' })).toBeNull();
});

it('marks my messages as read when everyone has read them', async () => {
  server.messages.g = [message(1, 'Mine first', { isMine: true }), message(2, 'Mine second', { isMine: true })];
  server.threads[0] = { ...server.threads[0], seenThrough: 1, lastMessage: summary(server.messages.g[1]) };
  await show();
  await open(/^Group A/);
  const log = within(await screen.findByRole('log'));
  await log.findByText('Mine second');
  expect([log.getAllByText('Read').length, log.getAllByText('Sent').length]).toEqual([1, 1]);
  const before = server.calls.length;
  await act(async () => live.handlers.onRead({ type: 'read', threadId: 'g', seenThrough: 2 }));
  await act(async () => live.handlers.onRead({ type: 'read', threadId: 'g', seenThrough: 1 })); // late
  expect(log.getAllByText('Read')).toHaveLength(2);
  expect(server.calls.length).toBe(before);
});

it('starts a conversation only when the first message is sent', async () => {
  await show();
  await open(/^Learner Two/);
  expect(screen.getByText('No messages yet')).toBeTruthy();
  expect(server.calls.some(call => call === 'POST threads/')).toBe(false);
  write('  أهلا  ');
  expect(await within(screen.getByRole('log')).findByText('أهلا')).toBeTruthy();
  await waitFor(() => expect(screen.queryByText('Sending…')).toBeNull());
  expect(server.messages.new).toHaveLength(1);
});

it('changes conversation at once, so nothing typed goes to the previous one', async () => {
  await show();
  await open(/^Group A/);
  fireEvent.click(within(screen.getByRole('list', { name: 'Conversations' })).getByRole('button', { name: /^Learner One/ }));
  write('Private');
  await waitFor(() => expect(server.messages.one.map(item => item.body)).toContain('Private'));
  expect(server.messages.g.map(item => item.body)).not.toContain('Private');
});

it('keeps a failed message and retries it with the same reference', async () => {
  await show();
  await open(/^Group A/);
  await screen.findByText('Old group text');
  server.fail = 'g/messages/';
  write('Try me');
  expect(await screen.findByText(/Not sent. It broke./)).toBeTruthy();
  // Still there after looking at another conversation.
  await open(/^Learner One/);
  await open(/^Group A/);
  server.fail = null;
  const sent = () => vi.mocked(fetch).mock.calls.filter(([, init]) => String(init?.body).includes('Try me')).map(([, init]) => JSON.parse(String(init?.body)).clientId);
  fireEvent.click(within(screen.getByText(/Not sent/)).getByRole('button', { name: 'Try again' }));
  await waitFor(() => expect(screen.queryByText(/Not sent/)).toBeNull());
  expect(sent()).toHaveLength(2);
  expect(new Set(sent()).size).toBe(1);
  expect(server.messages.g.filter(item => item.body === 'Try me')).toHaveLength(1);
});

it('shows a sent message once when it arrives live before the reply', async () => {
  await show();
  await open(/^Group A/);
  await screen.findByText('Old group text');
  let release = () => {};
  server.hold = new Promise(resolve => { release = resolve; });
  write('Only once');
  await screen.findByText('Sending…');
  const { clientId } = JSON.parse(String(vi.mocked(fetch).mock.lastCall?.[1]?.body));
  await arrive('g', 5, message(950, 'Only once', { isMine: true, clientId }));
  expect(within(screen.getByRole('log')).getAllByText('Only once')).toHaveLength(1);
  expect(screen.queryByText('Sending…')).toBeNull();
  server.messages.g.push(message(950, 'Only once', { isMine: true, clientId }));
  await act(async () => release());
  expect(within(screen.getByRole('log')).getAllByText('Only once')).toHaveLength(1);
});

it('loads older messages on request', async () => {
  server.messages.g = Array.from({ length: 60 }, (_, index) => message(index + 1, `Text ${index + 1}.`));
  server.threads[0].lastMessage = summary(server.messages.g[59]);
  await show();
  await open(/^Group A/);
  await screen.findByText('Text 11.');
  expect(screen.queryByText('Text 10.')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Load older messages' }));
  expect(await screen.findByText('Text 1.')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Load older messages' })).toBeNull();
});

it('finds an old message, loads back to it once, and marks it', async () => {
  // jsdom has no layout: message 5 is 700px down the list, everything else is at the top.
  const layout = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    return new DOMRect(0, this.getAttribute('data-message') === '5' ? 700 - screen.getByRole('log').scrollTop : 0, 0, 0);
  });
  server.messages.g = Array.from({ length: 60 }, (_, index) => message(index + 1, `Text ${index + 1}.`));
  server.messages.g[4] = message(5, 'About the Portfolio deadline');
  await show();
  await open(/^Group A/);
  await screen.findByText('Text 60.');
  choose('Options for Group A', 'Search');
  const box = screen.getByRole('textbox', { name: 'Search messages' });
  expect(document.activeElement).toBe(box);
  const before = server.calls.length;
  fireEvent.change(box, { target: { value: 'p' } });
  fireEvent.change(box, { target: { value: 'portfolio' } });
  const results = within(await screen.findByRole('list', { name: 'Messages found' }));
  expect(results.getByText('Portfolio').tagName).toBe('MARK');
  fireEvent.click(results.getByRole('button'));
  await waitFor(() => expect(screen.getByRole('log').scrollTop).toBe(700));
  layout.mockRestore();
  expect(server.calls.slice(before)).toEqual(['POST threads/g/search/', 'GET threads/g/messages/?before=11&through=5']);
  expect(screen.queryByRole('list', { name: 'Messages found' })).toBeNull(); // out of the way of the message
  fireEvent.change(box, { target: { value: 'zebra' } });
  await screen.findByText('No messages with “zebra”.');
  fireEvent.keyDown(box, { key: 'Escape' });
  expect(screen.queryByRole('search')).toBeNull();
});

it('reacts to a message, shows who did, and ignores news that arrives late', async () => {
  await show();
  await open(/^Group A/);
  const menu = await screen.findAllByRole('button', { name: 'Options for this message from Learner One' });
  fireEvent.click(menu[1]);
  fireEvent.click(within(within(screen.getByRole('group', { name: 'Options for this message from Learner One' })).getByRole('group', { name: 'React' })).getByRole('button', { name: 'Like' }));
  await screen.findByRole('button', { name: 'Reactions: Like 1' });
  expect(server.calls).toContain('POST messages/5/reaction/');
  const react = (reactionsVersion: number, ...names: string[]) => act(async () => live.handlers.onReaction({ type: 'reaction', threadId: 'g', messageId: 5, reactionsVersion, reactions: [{ emoji: '👍', count: names.length + 1, mine: true, names }] }));
  await react(90, 'Learner Two');
  await react(89);
  fireEvent.click(screen.getByRole('button', { name: 'Reactions: Like 2' }));
  const who = within(screen.getByRole('group', { name: 'Reactions' }));
  expect(who.getAllByRole('listitem').map(item => item.textContent)).toEqual(['You👍Like', 'Learner Two👍Like']);
  server.calls = Array(95).fill('');
  fireEvent.click(who.getByRole('button', { name: 'Remove my reaction' }));
  await waitFor(() => expect(screen.queryByRole('button', { name: /^Reactions/ })).toBeNull());
});

it('keeps favourites at the top, with a list of their own', async () => {
  await show();
  await open(/Learner Two/);
  choose('Options for Learner Two', 'Add to favourites'); // starts the conversation, without a message
  await waitFor(() => expect(rows()[0]).toContain('Learner Two'));
  fireEvent.click(screen.getByRole('button', { name: 'Favourites' }));
  expect(rows()).toHaveLength(1);
  choose('Options for Learner Two', 'Remove from favourites');
  await screen.findByText(/^No favourites yet/);
});

it('links to reported messages only for a reviewer', async () => {
  await show();
  expect(screen.queryByRole('link', { name: 'Message reports' })).toBeNull();
  cleanup();
  who.account = { id: account += 1, access: 'coach', role: 'staff' };
  Object.assign(server, { open: false, reviewer: true }); // also when the chat is not open to them
  render(<MemoryRouter><CoachMessagesPage /></MemoryRouter>);
  expect((await screen.findAllByRole('link', { name: 'Message reports' }))[0].getAttribute('href')).toBe('/safeguarding/message-reports');
});

it('reports a message from somebody else', async () => {
  await show();
  await open(/^Learner One/);
  await screen.findByRole('button', { name: 'Options for this message from Learner One' });
  choose('Options for this message from Learner One', 'Report');
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'safety' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send report' }));
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Send report' })).toBeNull());
  expect(server.calls).toContain('POST messages/3/report/');
});

it('says when loading fails, and recovers', async () => {
  server.fail = 'threads/';
  render(<MemoryRouter><CoachMessagesPage /></MemoryRouter>);
  await waitFor(() => expect(live.handlers).not.toBeNull());
  await act(async () => { live.handlers.onStatus('off'); });
  expect(await screen.findByText('Messages could not be loaded')).toBeTruthy();
  server.fail = null;
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  await screen.findByRole('list', { name: 'Conversations' });
  expect(screen.getByText(/will not appear by themselves/)).toBeTruthy();
});

it('keeps one connection across a page change and drops the last account', async () => {
  await show();
  cleanup();
  await show();
  expect([live.starts, live.stops]).toEqual([1, 1]); // the stop belongs to the test before
  cleanup();
  who.account = { id: account += 1, access: 'coach' };
  server.threads = [];
  live.handlers = null;
  await show();
  expect([live.starts, live.stops]).toEqual([2, 2]);
  expect(badge()).toBe('Messages');
});

it('stays out of sight until the server opens it to this person', async () => {
  const page = () => render(<MemoryRouter initialEntries={['/coach/messages']}><CoachMessagesPage /></MemoryRouter>);
  server.open = false;
  page();
  await screen.findByText('Messages are not open yet');
  expect(screen.queryByRole('link', { name: /Messages/ })).toBeNull();
  expect([live.starts, server.calls]).toEqual([0, []]); // nothing else was asked for
  cleanup();
  who.account = { ...who.account, id: account += 1 };
  server.fail = 'access/';
  page();
  await screen.findByText('Messages could not be opened');
  cleanup();
  Object.assign(server, { fail: null, open: true });
  page(); // a failure is not remembered
  await waitFor(() => expect(live.starts).toBe(1));
  expect(screen.getAllByRole('link', { name: /Messages/ }).length).toBeGreaterThan(0);
});

it('is private to the coach', async () => {
  who.coach = { hasCoachAccess: true, isViewingAsCoach: true };
  render(<MemoryRouter><CoachMessagesPage /></MemoryRouter>);
  expect(screen.getByText('These messages are private')).toBeTruthy();
  expect(screen.queryByRole('link', { name: /Messages/ })).toBeNull();
  expect([live.starts, server.calls.length]).toEqual([0, 0]);
  const allowed = (role: string, access: string) => mayAccessRoute('/coach/messages', { role, access } as Parameters<typeof mayAccessRoute>[1]);
  expect([allowed('staff', 'coach'), allowed('staff', 'enrolment'), allowed('admin', 'super-admin'), allowed('learner', 'coach')]).toEqual([true, false, false, false]);
});
