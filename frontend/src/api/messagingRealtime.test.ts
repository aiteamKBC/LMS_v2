import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { listenForMessages } from './messagingRealtime';

class FakeSocket {
  static all: FakeSocket[] = [];
  onopen?: () => void;
  onclose?: () => void;
  onmessage?: (event: { data: string }) => void;
  sent: Record<string, unknown>[] = [];
  closed = false;
  url: string;
  protocols: string[];
  constructor(url: string, protocols: string[]) { this.url = url; this.protocols = protocols; FakeSocket.all.push(this); }
  send(data: string) { this.sent.push(JSON.parse(data)); }
  close() { this.closed = true; }
  receive(frame: unknown) { this.onmessage?.({ data: JSON.stringify(frame) }); }
  goLive() {
    this.onopen?.();
    this.receive({ type: 'connection_ack', connectionTimeoutMs: 300000 });
    this.receive({ type: 'subscribe_success', id: 'messages' });
  }
}

const details = { enabled: true, url: 'wss://live.test/event/realtime', host: 'api.test', channel: '/messaging/one', token: 'claims.sig', renewAfterSeconds: 600 };
const fetchMock = vi.fn();
const reply = (body: unknown, status = 200) => ({ ok: status === 200, status, json: async () => body });
const handlers = { onMessage: vi.fn(), onRead: vi.fn(), onDeleted: vi.fn(), onSync: vi.fn(), onStatus: vi.fn() };
const settle = () => vi.advanceTimersByTimeAsync(0);
const socket = () => FakeSocket.all[FakeSocket.all.length - 1];
let hidden = false;
let stop = () => {};
const setHidden = (value: boolean) => { hidden = value; document.dispatchEvent(new Event('visibilitychange')); };

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  FakeSocket.all = [];
  hidden = false;
  fetchMock.mockReset().mockResolvedValue(reply(details));
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
});
afterEach(() => { stop(); vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const start = async () => { stop = listenForMessages(handlers); await settle(); };

it('subscribes to its own channel, then syncs and passes on messages', async () => {
  await start();
  const [protocol, header] = socket().protocols;
  expect(protocol).toBe('aws-appsync-event-ws');
  expect(header).toMatch(/^header-[\w-]+$/);
  const authorization = { host: 'api.test', Authorization: 'claims.sig' };
  expect(JSON.parse(atob(header.slice(7).replace(/-/g, '+').replace(/_/g, '/')))).toEqual(authorization);
  expect(handlers.onSync).not.toHaveBeenCalled();
  socket().goLive();
  expect(socket().sent).toEqual([{ type: 'connection_init' }, { type: 'subscribe', id: 'messages', channel: '/messaging/one', authorization }]);
  expect(handlers.onSync).toHaveBeenCalledTimes(1);
  const message = { type: 'message', threadId: 't', previousId: null, message: { id: 1, body: 'سلام' } };
  socket().receive({ type: 'data', id: 'messages', event: [JSON.stringify(message)] });
  expect(handlers.onMessage).toHaveBeenCalledWith(message);
  const read = { type: 'read', threadId: 't', seenThrough: 1 };
  socket().receive({ type: 'data', id: 'messages', event: [JSON.stringify(read), JSON.stringify({ type: 'deleted', threadId: 't', messageId: 1 }), JSON.stringify({ type: 'later' })] });
  expect(handlers.onRead.mock.calls).toEqual([[read]]);
  expect(handlers.onDeleted).toHaveBeenCalledTimes(1);
  expect(handlers.onMessage).toHaveBeenCalledTimes(1);
});

it('makes no request while idle except the ten-minute renewal', async () => {
  await start();
  socket().goLive();
  for (let minute = 0; minute < 29; minute += 1) {
    await vi.advanceTimersByTimeAsync(60_000);
    socket().receive({ type: 'ka' });
  }
  expect(fetchMock).toHaveBeenCalledTimes(3); // the start and two renewals
  expect(FakeSocket.all).toHaveLength(1);
});

it('reconnects with growing waits and syncs again', async () => {
  await start();
  socket().goLive();
  for (const [index, wait] of [1000, 2000, 4000].entries()) {
    socket().onclose?.();
    await vi.advanceTimersByTimeAsync(wait / 2 - 1);
    expect(FakeSocket.all).toHaveLength(index + 1);
    await vi.advanceTimersByTimeAsync(wait / 2 + 1);
    expect(FakeSocket.all).toHaveLength(index + 2);
  }
  socket().goLive();
  expect(handlers.onSync).toHaveBeenCalledTimes(2);
});

it('replaces a silent connection and one whose channel changed', async () => {
  await start();
  socket().goLive();
  await vi.advanceTimersByTimeAsync(301_000);
  expect(FakeSocket.all).toHaveLength(2);
  expect(FakeSocket.all[0].closed).toBe(true);
  socket().goLive();
  fetchMock.mockResolvedValue(reply({ ...details, channel: '/messaging/two' }));
  for (let minute = 0; minute < 10; minute += 1) {
    await vi.advanceTimersByTimeAsync(60_000);
    if (FakeSocket.all.length === 2) socket().receive({ type: 'ka' });
  }
  expect(FakeSocket.all).toHaveLength(3);
});

it('stops for good when signed out or switched off', async () => {
  for (const answer of [reply({}, 401), reply({ enabled: false })]) {
    fetchMock.mockClear().mockResolvedValue(answer);
    await start();
    await vi.advanceTimersByTimeAsync(600_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(handlers.onStatus).toHaveBeenLastCalledWith('off');
    stop();
  }
  expect(FakeSocket.all).toHaveLength(0);
});

it('listens for longer in a hidden page when asked to', async () => {
  const end = listenForMessages({ onMessage: () => {}, onSync: () => {}, hiddenMs: () => 180_000 });
  await settle();
  socket().goLive();
  setHidden(true);
  await vi.advanceTimersByTimeAsync(170_000);
  expect(socket().closed).toBe(false);
  await vi.advanceTimersByTimeAsync(20_000);
  expect(socket().closed).toBe(true);
  end();
});

it('pauses once hidden for a minute, resumes when shown, and ends when stopped', async () => {
  await start();
  socket().goLive();
  setHidden(true);
  await vi.advanceTimersByTimeAsync(30_000);
  setHidden(false);
  await settle();
  expect(FakeSocket.all).toHaveLength(1);
  setHidden(true);
  await vi.advanceTimersByTimeAsync(61_000);
  expect(socket().closed).toBe(true);
  setHidden(false);
  await settle();
  expect(FakeSocket.all).toHaveLength(2);
  stop();
  expect(socket().closed).toBe(true);
  socket().onclose?.();
  await vi.advanceTimersByTimeAsync(600_000);
  expect(FakeSocket.all).toHaveLength(2);
});
