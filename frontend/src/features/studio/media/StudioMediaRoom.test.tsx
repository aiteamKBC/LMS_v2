import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { activityTimerStorageKey } from '@/lib/activityTimer';
import { AppIcon } from '@/components/feature/AppIcon';
import { StudioMediaRoom } from './StudioMediaRoom';
import { StudioReadingListening } from '../reading/StudioReadingListening';
import { ActivityDialogPresentation } from '@/components/feature/ActivityDialogPresentation';
import { CompletionValidationError } from '@/lib/completionValidation';

const fixture = vi.hoisted(() => ({
  account: { id: 501, role: 'learner', subjectType: 'learner', subjectId: 42 },
  type: 'video', source: '/synthetic.webm', assigned: true, open: true, reflection: false,
  start: vi.fn(), checkpoint: vi.fn(), video: vi.fn(), component: vi.fn(),
}));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: fixture.account }, isInitialized: true }) }));
vi.mock('@/hooks/useLearnerWorkspaceAccess', () => ({ useLearnerWorkspaceAccess: () => ({ canProgress: true }) }));
vi.mock('@/hooks/useComponentAccessWindow', () => ({ useComponentAccessWindow: () => ({ open: fixture.open, holidays: [], holidayCalendarReady: true }) }));
vi.mock('@/api/timeTracking', () => ({ startTimeTracking: fixture.start, checkpointTimeTracking: fixture.checkpoint, resumeTimeTracking: vi.fn() }));
vi.mock('@/api/videos', () => ({ submitVideoProgress: fixture.video }));
vi.mock('@/api/components', () => ({ submitComponentProgress: fixture.component }));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: vi.fn(async () => ({ name: 'Synthetic learner', ksbs: [], componentProgress: [], videoProgress: [] })) }));
vi.mock('@/api/evidence', () => ({ fetchEvidence: vi.fn(async () => []) }));
vi.mock('@/api/reflectionSubmission', () => ({ loadLearningReflectionSubmission: vi.fn(async () => null) }));
vi.mock('@/pages/learner/video-watch/weekPreview', async original => ({
  ...await original<typeof import('@/pages/learner/video-watch/weekPreview')>(),
  placeActivity: () => ({ weekComponents: fixture.assigned ? [{
    componentId: 'MEDIA', title: 'Synthetic media', type: fixture.type,
    videoUrl: fixture.source, audioUrl: fixture.source, reflectionRequired: fixture.reflection,
    expectedOtjh: 1, ksbMappings: [{ code: 'K1', text: 'Synthetic knowledge' }],
  }] : [] }),
}));

const navigation = { weekHref: '/studio/week/M1/W1', pointHref: '/studio/week/M1/W1/point/P1', pointLabel: 'Synthetic point', eyebrow: 'Point 01', completionHref: null,
  previous: { href: '/previous', title: 'Earlier reading' }, next: { href: '/next', title: 'Next activity' } };
const key = activityTimerStorageKey('commercial', '42', 'MEDIA');
function listenControls() { return { speaking: false, paused: false, onRead: vi.fn(), stop: vi.fn(), pause: vi.fn(), resume: vi.fn() }; }

it.each(['video', 'podcast', 'audio'])('recovers a rejected Studio %s completion through the same shared date form', async type => {
  fixture.type = type; fixture.source = type === 'video' ? '/synthetic.webm' : '/synthetic.wav';
  const submit = type === 'video' ? fixture.video : fixture.component;
  submit.mockRejectedValueOnce(new CompletionValidationError('Outside official working hours.', 'outside_working_hours'));
  const page = render(<MemoryRouter><ActivityDialogPresentation.Provider value="studio"><StudioMediaRoom kind="commercial" learnerId="42" componentId="MEDIA" title="Synthetic media" navigation={navigation} /></ActivityDialogPresentation.Provider></MemoryRouter>);
  await screen.findByRole('button', { name: /Finish (video|listening)/ });
  vi.useFakeTimers(); fireEvent.playing(page.container.querySelector('video,audio')!); act(() => vi.advanceTimersByTime(5000)); vi.useRealTimers();
  fireEvent.click(screen.getByRole('button', { name: /Finish (video|listening)/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));
  const dialog = await screen.findByRole('dialog', { name: 'Please review your completion date and time' });
  expect(dialog.parentElement).toHaveStyle({ zIndex: 140 });
  expect(screen.queryByText('Completed', { exact: true })).toBeNull();
  fireEvent.change(screen.getByLabelText('Completion date'), { target: { value: '2026-01-15' } });
  fireEvent.change(screen.getByLabelText('Completion time'), { target: { value: '14' } });
  fireEvent.change(screen.getByLabelText('Completion minutes'), { target: { value: '30' } });
  fireEvent.click(screen.getByRole('button', { name: 'Final Submit' }));
  await screen.findByText('Completed', { exact: true });
  expect(submit).toHaveBeenCalledTimes(2);
  expect(submit.mock.calls[1][3]).toEqual({ ...submit.mock.calls[0][3], declaredCompletedAt: '2026-01-15T14:30:00' });
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:05');
  expect(type === 'video' ? fixture.component : fixture.video).not.toHaveBeenCalled();
});
function view() { return render(<MemoryRouter><StudioMediaRoom kind="commercial" learnerId="42" componentId="MEDIA" title="Synthetic media" navigation={navigation} /></MemoryRouter>); }
async function ready() {
  const result = view();
  await screen.findByRole('button', { name: /Finish (video|listening)/ });
  // The placement fixture is available before the async learner read finishes.
  // A completion button alone does not mean the player body has mounted.
  await waitFor(() => expect(screen.queryByText('Loading your media…')).not.toBeInTheDocument());
  return result;
}
beforeEach(() => {
  localStorage.clear();
  Object.assign(fixture, { account: { id: 501, role: 'learner', subjectType: 'learner', subjectId: 42 }, type: 'video', source: '/synthetic.webm', assigned: true, open: true, reflection: false });
  fixture.start.mockReset().mockResolvedValue({ sessionId: 'same-session', trackingToken: 'synthetic-token', startedAt: new Date().toISOString(), countingMode: 'active_playback', persistent: true });
  fixture.checkpoint.mockReset().mockImplementation(async (session, _kind, _component, _learnerKind, _id, seconds) => ({ ...session, savedSeconds: seconds }));
  fixture.video.mockReset().mockResolvedValue({ record: { timeTaken: '00:05', countedSeconds: 5 } });
  fixture.component.mockReset().mockResolvedValue({ record: { timeTaken: '00:05', countedSeconds: 5 } });
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Unapproved request'))));
  vi.stubGlobal('AppIcon', AppIcon); // Supplied by the production auto-import plugin.
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(function (this: HTMLMediaElement) {
    Object.defineProperty(this, 'paused', { configurable: true, value: true }); this.dispatchEvent(new Event('pause'));
  });
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(async function (this: HTMLMediaElement) {
    Object.defineProperty(this, 'paused', { configurable: true, value: false }); this.dispatchEvent(new Event('playing'));
  });
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('prepares the signed video session before making playback available', async () => {
  let connect!: (value: unknown) => void;
  fixture.start.mockReturnValue(new Promise(resolve => { connect = resolve; }));
  const page = view();
  await waitFor(() => expect(fixture.start).toHaveBeenCalledOnce());
  expect(page.container.querySelector('video')).toBeNull();
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:00');
  await act(async () => connect({ sessionId: 'prepared', trackingToken: 'synthetic',
    startedAt: new Date().toISOString(), countingMode: 'active_playback', persistent: true }));
  await waitFor(() => expect(page.container.querySelector('video')).not.toBeNull());
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:00');
});

it('offers a retry when video timing preparation fails without starting playback', async () => {
  fixture.start.mockRejectedValueOnce(new Error('Timing service unavailable'));
  const page = view();
  await screen.findByRole('button', { name: 'Try again' });
  expect(page.container.querySelector('video')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  await waitFor(() => expect(page.container.querySelector('video')).not.toBeNull());
  expect(fixture.start).toHaveBeenCalledTimes(2);
  expect(screen.queryByText('Timing service unavailable')).not.toBeInTheDocument();
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:00');
});

it.each([false, true])('records playback during a slow activation (paused before response: %s)', async pauseEarly => {
  const session = { sessionId: `slow-video-${pauseEarly}`, trackingToken: 'synthetic',
    startedAt: new Date().toISOString(), countingMode: 'active_playback' as const, persistent: true,
    timingProtocol: 1, playbackPrepared: true, activityKind: 'video' as const,
    activityId: 'MEDIA', learnerKind: 'commercial', learnerId: '42' };
  fixture.start.mockResolvedValue(session);
  const page = await ready();
  vi.useFakeTimers();
  const { anchorOwnedTiming } = await import('@/lib/ownedTiming');
  anchorOwnedTiming(session);
  let acknowledge!: (value: Response) => void;
  const reply = () => new Response(JSON.stringify({ sessionId: session.sessionId,
    verifiedSeconds: pauseEarly ? 5 : 27, elapsedMilliseconds: 27000, playbackPrepared: true }));
  const fetcher = vi.fn().mockReturnValueOnce(new Promise(resolve => { acknowledge = resolve; }))
    .mockImplementation(async () => reply());
  vi.stubGlobal('fetch', fetcher);
  const video = page.container.querySelector('video')!;
  fireEvent.playing(video);
  await act(async () => vi.advanceTimersByTimeAsync(5000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:05');
  if (pauseEarly) fireEvent.pause(video);
  await act(async () => vi.advanceTimersByTimeAsync(17000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent(pauseEarly ? '00:00:05' : '00:00:22');
  await act(async () => { acknowledge(reply()); await vi.advanceTimersByTimeAsync(0); });
  await act(async () => vi.advanceTimersByTimeAsync(5000));
  fireEvent.pause(video);
  await act(async () => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent(pauseEarly ? '00:00:05' : '00:00:27');
  const spans = fetcher.mock.calls.flatMap(([, init]) => JSON.parse(init.body).intervals as [number, number][]);
  expect(spans.length).toBeGreaterThan(0);
  expect(Math.max(...spans.map(([, end]) => end))).toBe(pauseEarly ? 5000 : 27000);
});

it('plays the linked reading companion without a second timer, progress write or completion action', async () => {
  fixture.type = 'podcast'; fixture.source = '/synthetic.wav';
  const stop = vi.fn(); const read = vi.fn();
  const pause = vi.mocked(HTMLMediaElement.prototype.pause);
  const page = render(<MemoryRouter><StudioReadingListening kind="commercial" learnerId="42" companions={[{ id: 'MEDIA', title: 'Assigned narration' }]} controls={{ ...listenControls(), onRead: read, stop }} /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: 'Read aloud' })); expect(read).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('tab', { name: 'Tutor conversation' })); expect(stop).toHaveBeenCalled();
  await waitFor(() => expect(page.container.querySelector('audio')).not.toBeNull());
  const audio = page.container.querySelector('audio')!;
  expect(audio).toHaveAttribute('src', '/synthetic.wav'); expect(audio).not.toHaveAttribute('autoplay');
  fireEvent.change(screen.getByLabelText('Conversation speed'), { target: { value: '1.5' } }); expect(audio.playbackRate).toBe(1.5);
  vi.useFakeTimers(); fireEvent.playing(audio); act(() => vi.advanceTimersByTime(6000)); fireEvent.pause(audio); vi.useRealTimers();
  expect(fixture.start).not.toHaveBeenCalled(); expect(fixture.checkpoint).not.toHaveBeenCalled();
  expect(fixture.component).not.toHaveBeenCalled(); expect(fixture.video).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: /Finish listening/ })).toBeNull();
  fireEvent.click(screen.getByRole('tab', { name: 'Device read-aloud' })); expect(pause).toHaveBeenCalled();
  expect(page.container.querySelector('audio')).toBeNull();
});

it.each(['unassigned', 'closed', 'another learner'])('refuses an unavailable reading recording: %s', async reason => {
  fixture.type = 'podcast'; fixture.source = '/synthetic.wav';
  if (reason === 'unassigned') fixture.assigned = false;
  if (reason === 'closed') fixture.open = false;
  if (reason === 'another learner') fixture.account = { ...fixture.account, subjectId: 99 };
  const page = render(<MemoryRouter><StudioReadingListening kind="commercial" learnerId="42" companions={[{ id: 'MEDIA', title: 'Assigned narration' }]} controls={listenControls()} /></MemoryRouter>);
  fireEvent.click(screen.getByRole('tab', { name: 'Tutor conversation' }));
  expect(await screen.findByText('This recording is not currently available.')).toBeVisible();
  expect(page.container.querySelector('audio')).toBeNull(); expect(fixture.start).not.toHaveBeenCalled();
});

it('keeps device narration available with no linked recording and supports keyboard tabs', () => {
  render(<MemoryRouter><StudioReadingListening kind="commercial" learnerId="42" companions={[]} controls={listenControls()} /></MemoryRouter>);
  fireEvent.keyDown(screen.getByRole('tab', { name: 'Device read-aloud' }), { key: 'ArrowRight' });
  expect(screen.getByRole('tab', { name: 'Tutor conversation' })).toHaveFocus();
  expect(screen.getByText(/No tutor recording is linked/)).toBeVisible();
  expect(fixture.start).not.toHaveBeenCalled();
});

it('offers actual asynchronously loaded voices, speed, pause/resume and stop with honest control states', () => {
  const events = new EventTarget();
  const voice: SpeechSynthesisVoice = { voiceURI: 'test-voice', name: 'Test device voice', lang: 'en-GB', default: false, localService: true };
  const getVoices = vi.fn<() => SpeechSynthesisVoice[]>(() => []);
  vi.stubGlobal('speechSynthesis', { getVoices, addEventListener: events.addEventListener.bind(events), removeEventListener: events.removeEventListener.bind(events) });
  const controls = listenControls();
  const renderPanel = () => <MemoryRouter><StudioReadingListening kind="commercial" learnerId="42" companions={[]} controls={{ ...controls }} /></MemoryRouter>;
  const page = render(renderPanel());
  expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Read aloud' })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Stop' })).toBeDisabled();
  expect(within(screen.getByLabelText('Voice')).getAllByRole('option')).toHaveLength(1);
  getVoices.mockReturnValue([voice]); act(() => events.dispatchEvent(new Event('voiceschanged')));
  fireEvent.change(screen.getByLabelText('Voice'), { target: { value: voice.voiceURI } });
  fireEvent.change(screen.getByLabelText('Speed'), { target: { value: '1.25' } });
  fireEvent.click(screen.getByRole('button', { name: 'Read aloud' }));
  expect(controls.onRead).toHaveBeenCalledWith({ voice, rate: 1.25 });
  controls.speaking = true; page.rerender(renderPanel());
  expect(screen.queryByRole('button', { name: 'Read aloud' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Pause' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Pause' })); expect(controls.pause).toHaveBeenCalledOnce();
  controls.paused = true; page.rerender(renderPanel());
  expect(screen.getByRole('status')).toHaveTextContent('Paused');
  fireEvent.click(screen.getByRole('button', { name: 'Resume' })); expect(controls.resume).toHaveBeenCalledOnce();
  controls.stop.mockClear(); fireEvent.click(screen.getByRole('button', { name: 'Stop' })); expect(controls.stop).toHaveBeenCalledOnce();
});

it.each(['video', 'podcast', 'audio'])('reuses the native %s player and canonical active-playback session', async type => {
  fixture.type = type; fixture.source = type === 'video' ? '/synthetic.webm' : '/synthetic.wav';
  const page = await ready();
  const media = page.container.querySelector(type === 'video' ? 'video' : 'audio')!;
  if (type === 'video') expect(media).toHaveAttribute('controls');
  else {
    expect(media).not.toHaveAttribute('controls');
    expect(media).toHaveAttribute('hidden');
    expect(screen.getByRole('button', { name: 'Play recording' })).toBeVisible();
  }
  expect(media).toHaveAttribute('src', fixture.source);
  expect(fixture.start).toHaveBeenCalledWith(type === 'video' ? 'video' : 'component', 'MEDIA', 'commercial', '42', 'active_playback');
  vi.useFakeTimers();
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:00');
  fireEvent.playing(media); act(() => vi.advanceTimersByTime(5000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:05');
  fireEvent.seeking(media); act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:05');
  fireEvent.playing(media); fireEvent.pause(media); act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:05');
  fireEvent.ended(media); vi.useRealTimers();
  fireEvent.click(screen.getByRole('button', { name: /Finish (video|listening)/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));
  const submit = type === 'video' ? fixture.video : fixture.component;
  await waitFor(() => expect(submit).toHaveBeenCalledOnce());
  // Canonical confirmCompletion for reflectionRequired=false is not an explicit
  // "skip reflection" choice: it preserves false and the component KSB mappings.
  expect(submit).toHaveBeenCalledWith('MEDIA', 'commercial', '42', expect.objectContaining({ timeTakenSeconds: 5, timeEntrySource: 'timer', trackingToken: 'synthetic-token', skipReflection: false, ksbs: ['K1'] }));
  expect(type === 'video' ? fixture.component : fixture.video).not.toHaveBeenCalled();
  expect(await screen.findByText('Completed', { exact: true })).toBeVisible();
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:05');
  expect(localStorage.getItem(key)).toBeNull();
});

it('restores the exact Tab View session/draft on refresh without a second start', async () => {
  localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 125, session: { sessionId: 'tab-session', trackingToken: 'tab-token', startedAt: new Date().toISOString(), countingMode: 'active_playback', persistent: true } }));
  await ready();
  await waitFor(() => expect(fixture.checkpoint).toHaveBeenCalled());
  expect(fixture.start).not.toHaveBeenCalled();
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:02:05');
  expect(fixture.checkpoint.mock.calls[0][0]).toMatchObject({ sessionId: 'tab-session' });
});

it('starts the Bunny activity clock from initial playback without a seek and never credits a paused seek', async () => {
  fixture.source = 'https://iframe.mediadelivery.net/embed/123/synthetic-video?autoplay=false';
  const page = await ready();
  const frame = page.container.querySelector('iframe');
  if (!frame?.contentWindow) throw new Error('Bunny frame did not mount');
  const source = frame.contentWindow;
  let paused = false;
  const emit = (event: string, value?: unknown, listener?: string) => {
    window.dispatchEvent(new MessageEvent('message', { origin: 'https://iframe.mediadelivery.net', source,
      data: JSON.stringify({ context: 'player.js', version: '0.0.11', event, value, listener }) }));
  };
  vi.spyOn(source, 'postMessage').mockImplementation(message => {
    const command = JSON.parse(String(message)) as { method: string; listener?: string };
    if (command.method === 'getPaused') emit('getPaused', paused, command.listener);
    if (command.method === 'getMuted') emit('getMuted', false, command.listener);
    if (command.method === 'getVolume') emit('getVolume', 60, command.listener);
  });
  vi.useFakeTimers();
  // Bunny has already started by the time subscriptions arrive: no replay of play.
  act(() => emit('ready'));
  act(() => vi.advanceTimersByTime(3000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:03');
  paused = true;
  act(() => { emit('pause'); emit('timeupdate', { seconds: 240, duration: 600 }); });
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:03');
  paused = false;
  act(() => emit('play'));
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:05');
  expect(fixture.start).toHaveBeenCalledOnce();
  expect(fixture.video).not.toHaveBeenCalled();
  expect(fixture.component).not.toHaveBeenCalled();
});

it.each(['staff', 'admin'].flatMap(role => ['video', 'podcast'].map(type => ({ role, type }))))('keeps $role $type preview playback read-only, including existing learner storage', async ({ role, type }) => {
  fixture.type = type; fixture.source = type === 'video' ? '/synthetic.webm' : '/synthetic.wav';
  fixture.account = { id: 9, role, subjectType: 'staff', subjectId: 9 };
  localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 125, session: null }));
  const before = localStorage.getItem(key), page = view();
  await screen.findByText(/Preview only/);
  fireEvent.playing(page.container.querySelector('video,audio')!);
  vi.useFakeTimers();act(() => vi.advanceTimersByTime(5000));
  expect(fixture.start).not.toHaveBeenCalled(); expect(fixture.checkpoint).not.toHaveBeenCalled();
  expect(fixture.video).not.toHaveBeenCalled(); expect(fixture.component).not.toHaveBeenCalled();
  expect(localStorage.getItem(key)).toBe(before);
  expect(screen.queryByRole('button', { name: /Finish (video|listening)/ })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Add manual time' })).toBeNull();
});

it.each(['unassigned', 'closed', 'other-learner'].flatMap(refusal => ['video', 'podcast'].map(type => ({ refusal, type }))))('does not expose $type media for $refusal access', async ({ refusal, type }) => {
  fixture.type = type; fixture.source = type === 'video' ? '/synthetic.webm' : '/synthetic.wav';
  if (refusal === 'unassigned') fixture.assigned = false;
  if (refusal === 'closed') fixture.open = false;
  if (refusal === 'other-learner') fixture.account.subjectId = 99;
  const page = view();
  await waitFor(() => expect(screen.queryByText('Loading your media…')).toBeNull());
  expect(page.container.querySelector('video,audio,iframe')).toBeNull();
  expect(fixture.start).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: 'Play recording' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Add manual time' })).toBeNull();
});

it.each([false, true])('opens manual video time directly and preserves the completion flow (reflection %s)', async reflection => {
  fixture.reflection = reflection;
  await ready();
  const manual = screen.getByRole('button', { name: 'Add manual time' });
  const finish = screen.getByRole('button', { name: 'Finish video' });
  expect(manual.compareDocumentPosition(finish) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.click(manual);
  const hours = await screen.findByLabelText('Hours spent');
  expect(hours).toHaveFocus();
  expect(screen.getByRole('button', { name: reflection ? 'Continue' : 'Confirm' })).toBeDisabled();
  expect(fixture.video).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Minutes spent'), { target: { value: '5' } });
  fireEvent.click(screen.getByRole('button', { name: reflection ? 'Continue' : 'Confirm' }));
  expect(fixture.video).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  if (reflection) {
    expect(await screen.findByRole('button', { name: /Add reflection/i })).toBeVisible();
    expect(fixture.video).not.toHaveBeenCalled();
  } else {
    await waitFor(() => expect(fixture.video).toHaveBeenCalledOnce());
    expect(fixture.video.mock.calls[0][3]).toMatchObject({ timeTakenSeconds: 300, timeEntrySource: 'input' });
  }
});

it('keeps manual entry cancellation unsaved and retains the draft when reopened', async () => {
  await ready();
  fireEvent.click(screen.getByRole('button', { name: 'Finish video' }));
  expect(screen.queryByLabelText('Hours spent')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Add manual time' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Add manual time' }));
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '7' } });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(fixture.video).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.getByRole('button', { name: 'Add manual time' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Add manual time' }));
  expect(await screen.findByLabelText('Minutes spent')).toHaveValue('07');
});

it('offers the existing reflection choice and form without a Tab View handoff', async () => {
  fixture.reflection = true;
  await ready();
  fireEvent.click(screen.getByRole('button', { name: 'Finish video' }));
  fireEvent.click(await screen.findByRole('button', { name: /Add reflection/i }));
  expect(await screen.findByRole('button', { name: 'Review' })).toBeVisible();
  expect(screen.queryByRole('link', { name: /Tab View/ })).toBeNull();
  expect(fixture.video).not.toHaveBeenCalled();
});

it('preserves previous/next and Point navigation without guessing an audiobook role from its title', async () => {
  fixture.type = 'podcast'; fixture.source = '/audiobook-narrated-lesson.wav';
  await ready();
  expect(screen.getByText('Podcast', { exact: true })).toBeVisible();
  expect(screen.getByRole('link', { name: /Previous activity/ })).toHaveAttribute('href', '/previous');
  expect(screen.getByRole('link', { name: /Next activity/ })).toHaveAttribute('href', '/next');
  expect(screen.getByRole('link', { name: 'Point Overview' })).toHaveAttribute('href', navigation.pointHref);
});

it('groups Point media destinations above the player without a duplicate return footer', async () => {
  const activitiesHref = `${navigation.pointHref}?tab=activities`;
  render(<MemoryRouter><StudioMediaRoom kind="commercial" learnerId="42" componentId="MEDIA" title="Synthetic media"
    navigation={{ ...navigation, embedded: true, previous: undefined, next: undefined }} /></MemoryRouter>);
  await screen.findByRole('button', { name: 'Finish video' });
  const links = within(screen.getByRole('navigation', { name: 'Studio activity navigation' }));
  expect(links.getByRole('link', { name: 'All Point activities' })).toHaveAttribute('href', activitiesHref);
  expect(links.getByRole('link', { name: 'Week Overview' })).toHaveAttribute('href', navigation.weekHref);
  expect(links.getByRole('link', { name: 'Point Overview' })).toHaveAttribute('href', navigation.pointHref);
  expect(screen.queryByRole('link', { name: 'Return to Point Overview' })).toBeNull();
  expect(screen.queryByRole('link', { name: navigation.pointLabel })).toBeNull();
});

it('retains the canonical external audio provider fallback without fabricating playback events', async () => {
  fixture.type = 'podcast'; fixture.source = 'https://podcast.example.test/episode/123';
  const page = await ready();
  expect(page.container.querySelector('iframe')).toHaveAttribute('src', fixture.source);
  expect(screen.getByRole('link', { name: 'Open in a new tab' })).toHaveAttribute('href', fixture.source);
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:00');
  expect(screen.queryByRole('button', { name: 'Play recording' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Add manual time' })).toBeNull();
});

it.each(['audio', 'podcast'])('uses the Reading Room controls on one %s player while retaining its activity timer', async type => {
  fixture.type = type; fixture.source = '/synthetic.wav';
  const page = await ready();
  const media = page.container.querySelector('audio')!;
  expect(page.container.querySelectorAll('audio')).toHaveLength(1);
  expect(fixture.start).toHaveBeenCalledOnce();
  Object.defineProperty(media, 'duration', { configurable: true, value: 120 }); fireEvent.loadedMetadata(media);
  vi.useFakeTimers();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Play recording' })); });
  act(() => vi.advanceTimersByTime(3000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:03');
  fireEvent.waiting(media); act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:03');
  fireEvent.playing(media);
  fireEvent.click(screen.getByRole('button', { name: 'Pause recording' }));
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:03');
  fireEvent.change(screen.getByRole('slider', { name: 'Recording position' }), { target: { value: '35' } });
  expect(media.currentTime).toBe(35);
  fireEvent.change(screen.getByLabelText('Conversation speed'), { target: { value: '1.5' } }); expect(media.playbackRate).toBe(1.5);
  fireEvent.change(screen.getByRole('slider', { name: 'Volume' }), { target: { value: '0.5' } }); expect(media.volume).toBe(0.5);
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  expect(media.currentTime).toBe(0);
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:03');
  expect(page.container.querySelector('audio')).toBe(media);
  expect(fixture.start).toHaveBeenCalledOnce();
  expect(fixture.component).not.toHaveBeenCalled();
  expect(fixture.video).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Finish listening' })).toBeVisible();
  vi.useRealTimers();
});

it('keeps the reading deck mounted while using its visible controls and preserves its canonical timer', async () => {
  fixture.type = 'podcast'; fixture.source = '/synthetic.wav';
  const page = render(<MemoryRouter><StudioMediaRoom kind="commercial" learnerId="42" componentId="MEDIA" title="Synthetic media" navigation={navigation} presentation="reading" /></MemoryRouter>);
  await screen.findByRole('button', { name: 'Finish listening' });
  await screen.findByRole('button', { name: 'Play recording' });
  const audio = page.container.querySelector('audio')!;
  Object.defineProperty(audio, 'duration', { configurable: true, value: 120 }); fireEvent.loadedMetadata(audio);
  expect(screen.getByRole('combobox', { name: 'Conversation speed' })).toBeVisible();
  fireEvent.change(screen.getByLabelText('Conversation speed'), { target: { value: '1.5' } });
  fireEvent.change(screen.getByRole('slider', { name: 'Volume' }), { target: { value: '0.5' } });
  expect(audio.playbackRate).toBe(1.5); expect(audio.volume).toBe(.5);
  vi.useFakeTimers(); fireEvent.playing(audio); act(() => vi.advanceTimersByTime(3000)); fireEvent.pause(audio); vi.useRealTimers();
  expect(screen.getByRole('button', { name: 'Stop' })).toBeVisible();
  expect(page.container.querySelectorAll('audio')).toHaveLength(1);
  expect(page.container.querySelector('audio')).toBe(audio);
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:03');
  expect(fixture.start).toHaveBeenCalledOnce();
  expect(fixture.component).not.toHaveBeenCalled();
});

it('restores a conversation bookmark without autoplay or merging it into activity time', async () => {
  fixture.type = 'podcast'; fixture.source = '/synthetic.wav';
  const bookmark = {};
  const room = () => <MemoryRouter><StudioMediaRoom kind="commercial" learnerId="42" componentId="MEDIA" title="Synthetic media" navigation={navigation} presentation="reading" playbackBookmark={bookmark} /></MemoryRouter>;
  const first = render(room());
  await screen.findByRole('button', { name: 'Finish listening' });
  const audio = first.container.querySelector('audio')!;
  Object.defineProperty(audio, 'readyState', { configurable: true, value: 1 });
  Object.defineProperty(audio, 'duration', { configurable: true, value: 120 }); fireEvent.loadedMetadata(audio);
  await waitFor(() => expect(screen.getByLabelText('Playback progress')).toHaveTextContent('2:00'));
  audio.currentTime = 32; audio.playbackRate = 1.5; audio.volume = .5; fireEvent.timeUpdate(audio);
  expect(bookmark).toMatchObject({ position: 32 });
  // Native media can reset its playhead during DOM detachment, before passive cleanup.
  Object.defineProperty(audio, 'isConnected', { configurable: true, value: false });
  audio.currentTime = 0; fireEvent.timeUpdate(audio);
  first.unmount();
  expect(bookmark).toMatchObject({ position: 32, rate: 1.5, volume: .5 });
  const second = render(room());
  await screen.findByRole('button', { name: 'Finish listening' });
  const restored = second.container.querySelector('audio')!;
  Object.defineProperty(restored, 'readyState', { configurable: true, value: 1 });
  Object.defineProperty(restored, 'duration', { configurable: true, value: 120 }); fireEvent.loadedMetadata(restored);
  await waitFor(() => expect(restored.currentTime).toBe(32));
  expect(restored.playbackRate).toBe(1.5); expect(restored.volume).toBe(.5);
  expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:00');
  expect(fixture.component).not.toHaveBeenCalled();
});

it('does not count rejected audio playback and shows the transport error', async () => {
  fixture.type = 'podcast'; fixture.source = '/synthetic.wav';
  await ready();
  vi.mocked(HTMLMediaElement.prototype.play).mockRejectedValueOnce(new Error('Playback blocked'));
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Play recording' })); });
  expect(screen.getByRole('alert')).toHaveTextContent('Playback could not start');
  vi.useFakeTimers(); act(() => vi.advanceTimersByTime(3000));
  expect(screen.getByLabelText('Activity time')).toHaveTextContent('00:00:00');
  expect(fixture.component).not.toHaveBeenCalled();
});
