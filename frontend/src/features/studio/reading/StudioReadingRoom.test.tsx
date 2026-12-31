import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { activityTimerStorageKey } from '@/lib/activityTimer';
import { accountReadingStorageKey } from '@/pages/learner/video-watch/useReadingPreferences';
const readingStorageKey = (component: string, suffix: string) => accountReadingStorageKey(501, component, suffix);
import { StudioReadingRoom, type StudioReadingNavigation } from './StudioReadingRoom';

const mocks = vi.hoisted(() => ({
  account: null as Record<string, unknown> | null,
  canProgress: true,
  accessOpen: true,
  completed: false,
  reflectionRequired: false,
  rendered: [] as { preferences: unknown; showToolbar: unknown }[],
  startTimeTracking: vi.fn(),
  checkpointTimeTracking: vi.fn(),
  submitComponentProgress: vi.fn(),
}));

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: mocks.account }, isInitialized: true }) }));
vi.mock('@/hooks/useLearnerWorkspaceAccess', () => ({
  useLearnerWorkspaceAccess: () => ({ canProgress: mocks.canProgress, showReadOnlyNotice: !mocks.canProgress }),
}));
vi.mock('@/hooks/useComponentAccessWindow', () => ({
  useComponentAccessWindow: () => ({ open: mocks.accessOpen, currentTimeLabel: '', closedReason: null, outsideWorkingHours: false, outsideReason: null }),
}));
vi.mock('@/api/timeTracking', () => ({
  startTimeTracking: mocks.startTimeTracking,
  checkpointTimeTracking: mocks.checkpointTimeTracking,
  resumeTimeTracking: vi.fn(),
}));
vi.mock('@/api/components', () => ({ submitComponentProgress: mocks.submitComponentProgress }));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: vi.fn(async () => ({ synthetic: true })) }));
vi.mock('@/pages/learner/video-watch/weekPreview', async importOriginal => ({
  ...await importOriginal<typeof import('@/pages/learner/video-watch/weekPreview')>(),
  placeActivity: () => ({ weekTitle: 'Stakeholder foundations', weekLabel: 'Week 01: Stakeholder foundations', weekComponents: [{
    componentId: 'READ-1', title: 'Synthetic reading', type: 'reading', contentHtml: '<p>Canonical synthetic text.</p>',
    expectedOtjh: 1, reflectionRequired: mocks.reflectionRequired,
  }] }),
}));
vi.mock('@/utils/learnerJourney', async importOriginal => ({
  ...await importOriginal<typeof import('@/utils/learnerJourney')>(),
  completedComponentIds: () => new Set<string>(),
  isComponentComplete: (_component: unknown, done: Set<string>) => mocks.completed || done.has('READ-1'),
  isOpenableComponent: () => true,
}));
// The canonical renderer is covered by Tab View's own suites; here we assert
// that Studio reuses it with its settings and without the Tab View toolbar.
vi.mock('@/pages/learner/video-watch/page', async importOriginal => {
  const { useEffect } = await import('react');
  return {
    ...await importOriginal<typeof import('@/pages/learner/video-watch/page')>(),
    AccessibleReadingMaterial: (props: { component: { contentHtml: string }; onReady?: () => void; preferences: unknown; showToolbar: boolean }) => {
      mocks.rendered.push({ preferences: props.preferences, showToolbar: props.showToolbar });
      const { onReady } = props;
      useEffect(() => { onReady?.(); }, [onReady]);
      return <div data-testid="canonical-reading" data-reading-text dangerouslySetInnerHTML={{ __html: props.component.contentHtml }} />;
    },
  };
});

const navigation: StudioReadingNavigation = {
  weekHref: '/studio/week/M1/W2', pointHref: '/studio/week/M1/W2/point/P1', pointLabel: 'Channel choices',
  eyebrow: 'Point 01 · Reading Room', completionHref: '/learner/component/apprenticeship/42/READ-1?week=Week%202',
  previous: { href: '/studio/week/M1/W2/point/P1/activity/PREV', title: 'Earlier activity' },
  next: { href: '/studio/week/M1/W2/point/P1/activity/NEXT', title: 'Later activity' },
};
const workspaceUrl = '/learner_api/reading-workspaces/apprenticeship/42/READ-1/';
const version = 'a'.repeat(64);
const learner = { id: 501, role: 'learner', subjectType: 'learner', subjectId: 42 };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

function view() {
  return render(<MemoryRouter><StudioReadingRoom kind="apprenticeship" learnerId="42" componentId="READ-1" title="Synthetic reading" navigation={navigation} /></MemoryRouter>);
}

it('embeds the canonical reading controls and notebook without duplicating the Point header or navigation', async () => {
  render(<MemoryRouter><StudioReadingRoom kind="apprenticeship" learnerId="42" componentId="READ-1" title="Synthetic reading" navigation={{ ...navigation, embedded: true }} /></MemoryRouter>);
  await screen.findByTestId('canonical-reading');
  expect(screen.getByRole('heading', { name: 'Synthetic reading', level: 2 })).toBeVisible();
  expect(screen.getByRole('button', { name: 'My Notebook' })).toBeVisible();
  expect(screen.getAllByRole('navigation', { name: 'Studio activity navigation' })).toHaveLength(1);
  expect(screen.queryByRole('navigation', { name: 'Activity navigation' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Finish reading' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Reading settings' })).toBeNull();
  expect(screen.getByRole('region', { name: 'Reading settings' })).toBeVisible();
  expect(screen.getByLabelText('Typeface')).toBeVisible();
  expect(screen.getByRole('group', { name: 'Reading tools' })).toBeVisible();
});

let fetchMock: ReturnType<typeof vi.fn<(url: string, init?: RequestInit) => Promise<Response>>>;

beforeEach(() => {
  localStorage.clear();
  mocks.account = learner; mocks.canProgress = true; mocks.accessOpen = true; mocks.completed = false; mocks.reflectionRequired = false; mocks.rendered = [];
  mocks.startTimeTracking.mockReset().mockResolvedValue({
    trackingToken: 'synthetic-token', startedAt: '2026-12-08T09:00:00Z', sessionId: 'session-1', countingMode: 'visible_page', persistent: true,
  });
  mocks.checkpointTimeTracking.mockReset().mockImplementation(async (session: unknown) => session);
  mocks.submitComponentProgress.mockReset().mockResolvedValue({ record: { countedSeconds: 125, timeTaken: '00:02:05' } });
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === workspaceUrl && (!init?.method || init.method === 'GET')) {
      return json({ componentId: 'READ-1', documentVersion: version, revision: 0, notes: [], updatedAt: null });
    }
    throw new Error(`Unexpected request ${init?.method ?? 'GET'} ${url}`);
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it('includes the activity week and written note in the downloaded notebook', async () => {
  fetchMock.mockResolvedValue(json({ componentId: 'READ-1', documentVersion: version, revision: 1,
    updatedAt: null, notes: [{ id: 'n1', text: 'Saved takeaway', updatedAt: '2026-12-31T10:00:00Z' }] }));
  const create = vi.fn<(blob: Blob) => string>(() => 'blob:synthetic-notes');
  vi.stubGlobal('URL', class extends URL { static createObjectURL = create; static revokeObjectURL = vi.fn(); });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  view();
  await screen.findByTestId('canonical-reading');
  fireEvent.click(await screen.findByRole('button', { name: 'Download my notes' }));
  const contents = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result)); reader.onerror = () => reject(reader.error);
    reader.readAsText(create.mock.calls[0][0]);
  });
  expect(contents).toBe('Week Name: Week 01: Stakeholder foundations\nNote Name: Saved takeaway\nDate: 31/12/2026\n');
  expect(fetchMock.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(true);
});

it('pauses only the reading clock while a separately tracked listening activity is open and resumes the same draft', async () => {
  const room = (open: boolean) => <MemoryRouter><StudioReadingRoom kind="apprenticeship" learnerId="42" componentId="READ-1" title="Synthetic reading" navigation={navigation} listeningActivityOpen={open} /></MemoryRouter>;
  const page = render(room(false));
  await screen.findByTestId('canonical-reading');
  await waitFor(() => expect(mocks.startTimeTracking).toHaveBeenCalledOnce());
  const key = activityTimerStorageKey('apprenticeship', '42', 'READ-1');
  vi.useFakeTimers();
  try {
    // Restart the clock under the deterministic scheduler.
    page.rerender(room(true)); page.rerender(room(false));
    act(() => vi.advanceTimersByTime(3000));
    const before = JSON.parse(localStorage.getItem(key)!).elapsedSeconds;
    expect(before).toBeGreaterThanOrEqual(3);
    page.rerender(room(true));
    act(() => vi.advanceTimersByTime(7000));
    expect(JSON.parse(localStorage.getItem(key)!).elapsedSeconds).toBe(before);
    page.rerender(room(false));
    act(() => vi.advanceTimersByTime(2000));
    expect(JSON.parse(localStorage.getItem(key)!).elapsedSeconds).toBe(before + 2);
    expect(JSON.parse(localStorage.getItem(key)!).session.trackingToken).toBe('synthetic-token');
    expect(mocks.startTimeTracking).toHaveBeenCalledOnce();
    expect(mocks.submitComponentProgress).not.toHaveBeenCalled();
  } finally { vi.useRealTimers(); }
});

describe('Studio Reading Room', () => {
  it('restores this reading’s unsaved notebook editor without copying it to a different reading buffer', async () => {
    const memory = {};
    const room = (draftMemory: typeof memory) => <MemoryRouter><StudioReadingRoom kind="apprenticeship" learnerId="42" componentId="READ-1" title="Synthetic reading" navigation={{ ...navigation, embedded: true }} presentation="reference" draftMemory={draftMemory} /></MemoryRouter>;
    const first = render(room(memory));
    fireEvent.change(await screen.findByPlaceholderText('Key takeaway, question or next step…'), { target: { value: 'Unfinished note for this reading' } });
    first.unmount();
    const other = render(room({}));
    expect(await screen.findByPlaceholderText('Key takeaway, question or next step…')).toHaveValue('');
    other.unmount();
    render(room(memory));
    expect(await screen.findByPlaceholderText('Key takeaway, question or next step…')).toHaveValue('Unfinished note for this reading');
    expect(fetchMock.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(true);
  });

  it('starts reference mode in focus and preserves the notebook draft when leaving and re-entering focus', async () => {
    render(<MemoryRouter><StudioReadingRoom kind="apprenticeship" learnerId="42" componentId="READ-1" title="Synthetic reading" navigation={{ ...navigation, embedded: true }} presentation="reference" resourceNavigation={<nav><button>Assigned chapter</button></nav>} /></MemoryRouter>);
    await screen.findByTestId('canonical-reading');
    const exitFocus = screen.getByRole('button', { name: 'Exit focus mode' });
    expect(exitFocus).toHaveAttribute('aria-pressed', 'true');
    expect(exitFocus.closest('[data-reading-focus]')).toHaveAttribute('data-reading-focus', 'true');
    expect(screen.getByRole('complementary', { name: 'Notebook and reading settings' })).toHaveAttribute('data-drawer', 'true');
    expect(screen.getByRole('complementary', { name: 'Notebook and reading settings' })).toHaveAttribute('data-open', 'false');
    fireEvent.click(exitFocus);
    expect(screen.getByRole('button', { name: 'Enter focus mode' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('complementary', { name: 'Notebook and reading settings' })).toHaveAttribute('data-drawer', 'false');
    const settings = screen.getByRole('button', { name: 'Reading settings' });
    expect(settings).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByLabelText('Typeface')).toBeVisible();
    const notebook = screen.getByRole('region', { name: 'My Notebook' });
    expect(notebook.compareDocumentPosition(screen.getByRole('region', { name: 'Reading settings' })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const draft = await screen.findByPlaceholderText('Key takeaway, question or next step…');
    fireEvent.change(draft, { target: { value: 'Preserve this unsaved note' } });
    fireEvent.click(settings);
    expect(screen.getByLabelText('Typeface')).not.toBeVisible();
    fireEvent.click(settings);
    expect(screen.getByLabelText('Typeface')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Reading resources' }));
    expect(screen.getByRole('dialog', { name: 'Reading resources' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Assigned chapter' }));
    expect(screen.getByRole('dialog', { name: 'Reading resources' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Close reading resources' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(draft).toHaveValue('Preserve this unsaved note');
    fireEvent.click(screen.getByRole('button', { name: 'Enter focus mode' }));
    fireEvent.click(screen.getByRole('button', { name: 'Reading settings and notebook' }));
    expect(screen.getByRole('dialog', { name: 'Notebook and reading settings' })).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Key takeaway, question or next step…')).toBe(draft);
    expect(draft).toHaveValue('Preserve this unsaved note');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: 'Notebook and reading settings' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Close reading settings and notebook' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Exit focus mode' }));
    expect(draft).toHaveValue('Preserve this unsaved note');
    expect(fetchMock.mock.calls.every(([, init]) => !init?.method || init.method === 'GET')).toBe(true);
  });
  it.each([true, false])('keeps settings expanded while using the notebook (embedded: %s)', async embedded => {
    render(<MemoryRouter><StudioReadingRoom kind="apprenticeship" learnerId="42" componentId="READ-1" title="Synthetic reading" navigation={{ ...navigation, embedded }} /></MemoryRouter>);
    await screen.findByTestId('canonical-reading');
    expect(screen.getByLabelText('Typeface')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Reading settings' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: embedded ? 'My Notebook' : 'Reading notebook' }));
    expect(screen.getByLabelText('Typeface')).toBeVisible();
    fireEvent.change(screen.getByLabelText('Typeface'), { target: { value: 'sans' } });
    expect(screen.getByLabelText('Typeface')).toBeVisible();
    expect(mocks.rendered.at(-1)?.preferences).toMatchObject({ font: 'sans' });
  });

  it('renders canonical reading through the existing renderer without completing the activity', async () => {
    view();
    expect(await screen.findByTestId('canonical-reading')).toHaveTextContent('Canonical synthetic text.');
    expect(screen.getByRole('heading', { level: 1, name: 'Synthetic reading' })).toBeVisible();
    expect(mocks.rendered.at(-1)?.showToolbar).toBe(false);
    await waitFor(() => expect(mocks.startTimeTracking).toHaveBeenCalledWith('component', 'READ-1', 'apprenticeship', '42', 'visible_page'));
    expect(mocks.submitComponentProgress).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Finish reading' })).toBeEnabled();
    expect(screen.queryByRole('link', { name: /Finish and record in Tab View/ })).toBeNull();
  });

  it('provides shared Week/Point navigation and previous/next without a duplicate return', async () => {
    view();
    await screen.findByTestId('canonical-reading');
    expect(screen.getByRole('link', { name: /Week Overview/ })).toHaveAttribute('href', navigation.weekHref);
    expect(screen.getByRole('link', { name: 'Point Overview' })).toHaveAttribute('href', navigation.pointHref);
    expect(screen.queryByRole('link', { name: 'Return to Point Overview' })).toBeNull();
    expect(screen.getByRole('link', { name: 'All Point activities' })).toHaveAttribute('href', `${navigation.pointHref}?tab=activities`);
    expect(screen.getByRole('link', { name: /Previous activity.*Earlier activity/ })).toHaveAttribute('href', navigation.previous!.href);
    expect(screen.getByRole('link', { name: /Next activity.*Later activity/ })).toHaveAttribute('href', navigation.next!.href);
  });

  it('resumes the Tab View timing draft instead of starting a second count', async () => {
    const key = activityTimerStorageKey('apprenticeship', '42', 'READ-1');
    localStorage.setItem(key, JSON.stringify({
      elapsedSeconds: 125,
      session: { trackingToken: 'tab-view-token', startedAt: '2026-12-08T08:00:00Z', sessionId: 'tab-view-session', countingMode: 'visible_page', persistent: true },
    }));
    mocks.checkpointTimeTracking.mockImplementation(async (session: unknown) => ({ ...(session as object), savedSeconds: 125 }));
    view();
    await screen.findByTestId('canonical-reading');
    await waitFor(() => expect(mocks.checkpointTimeTracking).toHaveBeenCalled());
    expect(mocks.startTimeTracking).not.toHaveBeenCalled();
    expect(mocks.checkpointTimeTracking.mock.calls[0][0]).toMatchObject({ sessionId: 'tab-view-session' });
    // Resumed from the shared draft (125 s), not added to it (250 s).
    expect(screen.getByText(/^00:02:0\d$/)).toBeVisible();
    expect(JSON.parse(localStorage.getItem(key)!).elapsedSeconds).toBeLessThan(130);
  });

  it('does not start timing for a completed reading or a read-only preview', async () => {
    mocks.completed = true;
    const first = view();
    expect(await screen.findByText('Completed')).toBeVisible();
    expect(screen.getByText('Reading complete')).toBeVisible();
    expect(screen.queryByRole('link', { name: /Finish and record/ })).toBeNull();
    first.unmount();
    mocks.completed = false; mocks.canProgress = false;
    view();
    await screen.findByTestId('canonical-reading');
    expect(screen.getByText('Preview: reading time is not recorded')).toBeVisible();
    expect(mocks.startTimeTracking).not.toHaveBeenCalled();
  });

  it('keeps notes private in a staff preview and never saves preferences for the learner', async () => {
    mocks.account = { id: 9, role: 'admin', subjectType: 'staff', subjectId: 9 };
    view();
    await screen.findByTestId('canonical-reading');
    expect(screen.getByText(/private to the learner/)).toBeVisible();
    fireEvent.change(screen.getByLabelText(/Text size/), { target: { value: '22' } });
    expect(mocks.rendered.at(-1)?.preferences).toMatchObject({ fontSize: 22 });
    expect(localStorage.getItem(readingStorageKey('READ-1', 'preferences'))).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(mocks.startTimeTracking).not.toHaveBeenCalled();
    expect(mocks.submitComponentProgress).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Finish reading' })).toBeNull();
    expect(screen.getByText(/Preview only/)).toBeVisible();
  });

  it('applies and keeps reading settings in the key shared with Tab View', async () => {
    localStorage.setItem(readingStorageKey('READ-1', 'preferences'), JSON.stringify({ fontSize: 20, lineHeight: 2 }));
    view();
    await screen.findByTestId('canonical-reading');
    expect(mocks.rendered.at(-1)?.preferences).toMatchObject({ fontSize: 20, lineHeight: 2 });
    fireEvent.change(screen.getByLabelText('Typeface'), { target: { value: 'dyslexia' } });
    expect(JSON.parse(localStorage.getItem(readingStorageKey('READ-1', 'preferences'))!)).toMatchObject({ font: 'dyslexia', fontSize: 20 });
    fireEvent.click(screen.getByRole('button', { name: 'Reset display' }));
    expect(JSON.parse(localStorage.getItem(readingStorageKey('READ-1', 'preferences'))!)).toMatchObject({ font: 'default', fontSize: 16 });
  });
});

describe('Studio reading notebook', () => {
  function respond(handler: (url: string, init?: RequestInit) => Response | Promise<Response>) {
    const initial = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => (
      init?.method === 'PUT' ? handler(url, init) : initial(url, init)
    ));
  }

  it('saves a note with its selected passage against the loaded revision', async () => {
    respond((_url, init) => {
      const body = JSON.parse(String(init!.body));
      expect(body).toMatchObject({ documentVersion: version, revision: 0 });
      expect(body.notes[0]).toMatchObject({ text: 'My takeaway', passage: 'Canonical synthetic text.' });
      expect(body.notes[0]).toMatchObject({ colour: 'green', anchor: { surface: 'text:0', start: 0, end: 25, prefix: '', suffix: '' } });
      expect(init!.headers).toMatchObject({ 'X-Requested-With': 'XMLHttpRequest' });
      return json({ componentId: 'READ-1', documentVersion: version, revision: 1, updatedAt: '2026-12-08T10:00:00Z',
        notes: [{ ...body.notes[0], createdAt: '2026-12-08T10:00:00Z', updatedAt: '2026-12-08T10:00:00Z' }] });
    });
    view();
    const reading = await screen.findByTestId('canonical-reading');
    await screen.findByText('Notes are private to you');
    const range = document.createRange();
    range.selectNodeContents(reading.querySelector('p')!);
    window.getSelection()!.removeAllRanges();
    window.getSelection()!.addRange(range);
    fireEvent.click(screen.getByRole('button', { name: 'Use selected text' }));
    expect(screen.getByText('Canonical synthetic text.', { selector: 'blockquote' })).toBeVisible();
    fireEvent.change(screen.getByLabelText(/Add a note/), { target: { value: 'My takeaway' } });
    fireEvent.click(screen.getByRole('radio', { name: 'Green' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save note' })); });
    expect(await screen.findByText('All notes saved')).toBeVisible();
    expect(screen.getByRole('list', { name: 'Saved notes' })).toHaveTextContent('My takeaway');
    expect(screen.getByRole('list', { name: 'Saved notes' }).querySelector('blockquote')).toHaveStyle({ backgroundColor: '#86efac' });
  });

  it('reports a revision conflict, keeps the draft and loads the latest copy on request', async () => {
    respond(() => json({
      error: 'Your notebook changed in another window. Review the latest notes and save again.', code: 'revision_conflict',
      workspace: { componentId: 'READ-1', documentVersion: version, revision: 3, updatedAt: null,
        notes: [{ id: 'other', text: 'Saved in another tab', createdAt: 'x', updatedAt: '2026-12-08T09:30:00Z' }] },
    }, 409));
    view();
    await screen.findByText('Notes are private to you');
    fireEvent.change(screen.getByLabelText(/Add a note/), { target: { value: 'Draft from this tab' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save note' })); });
    expect(await screen.findByText(/changed in another window/)).toBeVisible();
    expect(screen.getByLabelText(/Add a note/)).toHaveValue('Draft from this tab');
    fireEvent.click(screen.getByRole('button', { name: 'Load latest notes' }));
    expect(screen.getByRole('list', { name: 'Saved notes' })).toHaveTextContent('Saved in another tab');
    expect(screen.getByLabelText(/Add a note/)).toHaveValue('Draft from this tab');
  });

  it('shows a save error with retry and does not claim success', async () => {
    let attempts = 0;
    respond((_url, init) => {
      attempts += 1;
      if (attempts === 1) return json({ error: 'Your reading notebook is unavailable right now.' }, 503);
      const body = JSON.parse(String(init!.body));
      return json({ componentId: 'READ-1', documentVersion: version, revision: 1, updatedAt: null, notes: body.notes });
    });
    view();
    await screen.findByText('Notes are private to you');
    fireEvent.change(screen.getByLabelText(/Add a note/), { target: { value: 'Retry me' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save note' })); });
    expect(await screen.findByText(/notebook is unavailable/)).toBeVisible();
    expect(screen.queryByText('All notes saved')).toBeNull();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retry' })); });
    expect(await screen.findByText('All notes saved')).toBeVisible();
    expect(attempts).toBe(2);
  });

  it('edits and deletes saved notes', async () => {
    const saved = [{ id: 'n1', text: 'First', createdAt: 'a', updatedAt: '2026-12-08T09:00:00Z' }];
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (init?.method === 'PUT') {
        const body = JSON.parse(String(init.body));
        return json({ componentId: 'READ-1', documentVersion: version, revision: body.revision + 1, updatedAt: null, notes: body.notes });
      }
      return json({ componentId: 'READ-1', documentVersion: version, revision: 4, updatedAt: null, notes: saved });
    });
    view();
    expect(await screen.findByText('Notes restored from your last visit')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByLabelText(/Edit note/), { target: { value: 'First, revised' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Update note' })); });
    expect(await screen.findByText('First, revised')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /Delete note/ }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Delete' })); });
    await waitFor(() => expect(screen.queryByRole('list', { name: 'Saved notes' })).toBeNull());
    const puts = fetchMock.mock.calls.filter(([, init]) => init?.method === 'PUT').map(([, init]) => JSON.parse(String(init.body)));
    expect(puts.map(body => body.revision)).toEqual([4, 5]);
    expect(puts[1].notes).toEqual([]);
  });

  it('offers retry when the notebook cannot load', async () => {
    fetchMock.mockImplementationOnce(async () => json({ error: 'Your reading notebook is unavailable right now.' }, 503));
    view();
    expect(await screen.findByText(/notebook is unavailable/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Notes are private to you')).toBeVisible();
  });
});

vi.mock('@/hooks/useAuth.helpers', async importOriginal => ({
  ...await importOriginal<typeof import('@/hooks/useAuth.helpers')>(),
  AuthContext: (await import('react')).createContext({ auth: { get account() { return mocks.account; } } }),
}));

vi.mock('@/components/feature/ReflectionWindow', () => ({
  ReflectionWindow: ({ onSubmit }: { onSubmit: (reflection: { ksbs: string[]; feedback: string; reportedTime: string }) => Promise<void> }) =>
    <button onClick={() => void onSubmit({ ksbs: ['K1'], feedback: 'Synthetic reflection', reportedTime: '2 minutes' })}>Submit test reflection</button>,
}));

describe('Studio canonical completion', () => {
  function draft() {
    const key = activityTimerStorageKey('apprenticeship', '42', 'READ-1');
    localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 125, session: {
      trackingToken: 'tab-view-token', startedAt: '2026-12-08T08:00:00Z', sessionId: 'tab-view-session', countingMode: 'visible_page', persistent: true,
    } }));
    return key;
  }
  it('submits the existing Tab View duration and planned OTJH contract in Studio and clears the same draft', async () => {
    const key = draft();
    view();
    await screen.findByTestId('canonical-reading');
    fireEvent.click(screen.getByRole('button', { name: 'Finish reading' }));
    expect(await screen.findByRole('dialog')).toHaveTextContent('Confirm reading completion?');
    fireEvent.click(screen.getByRole('button', { name: /^Confirm$/ }));
    await waitFor(() => expect(mocks.submitComponentProgress).toHaveBeenCalledOnce());
    expect(mocks.submitComponentProgress).toHaveBeenCalledWith('READ-1', 'apprenticeship', '42', expect.objectContaining({
      timeTakenSeconds: 125, timeEntrySource: 'timer', startedAt: '2026-12-08T08:00:00Z', trackingToken: 'tab-view-token',
      componentType: 'reading', plannedOtjh: '1h', skipReflection: false,
    }));
    await screen.findByText('Completed');
    expect(screen.getByText('Recorded time').parentElement).toHaveTextContent('00:02:05');
    expect(localStorage.getItem(key)).toBeNull();
    expect(mocks.startTimeTracking).not.toHaveBeenCalled();
  });
  it('uses the existing reflection branch without navigating out of Studio', async () => {
    draft(); mocks.reflectionRequired = true;
    view(); await screen.findByTestId('canonical-reading');
    fireEvent.click(screen.getByRole('button', { name: 'Finish reading' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, add reflection' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Submit test reflection' }));
    await waitFor(() => expect(mocks.submitComponentProgress).toHaveBeenCalledOnce());
    expect(mocks.submitComponentProgress.mock.calls[0][3]).toMatchObject({ feedback: 'Synthetic reflection', ksbs: ['K1'], timeTakenSeconds: 125, skipReflection: false });
    await screen.findByText('Completed');
  });
  it('retains the timing draft on a failed completion and permits retry', async () => {
    const key = draft(); mocks.submitComponentProgress.mockRejectedValueOnce(new Error('Save unavailable'));
    view(); await screen.findByTestId('canonical-reading');
    fireEvent.click(screen.getByRole('button', { name: 'Finish reading' }));
    fireEvent.click(await screen.findByRole('button', { name: /^Confirm$/ }));
    await waitFor(() => expect(screen.getAllByText('Save unavailable').length).toBeGreaterThan(0));
    expect(JSON.parse(localStorage.getItem(key)!).session.sessionId).toBe('tab-view-session');
    fireEvent.click(screen.getByRole('button', { name: /^Confirm$/ }));
    await screen.findByText('Completed');
    expect(localStorage.getItem(key)).toBeNull();
  });
});
