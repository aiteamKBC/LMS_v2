import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import type { WeeklyLearningDetail } from '@/api/weeklyLearning';
import { StudioAI } from './StudioAI';
import { aiDestination } from './navigation';
import { askStudioAI, type AIAction, type AISource } from './api';
import { StudioPageTimer } from '../lovable/StudioPageTimer';
import contentCases from './contentQuestionCases.json';

const mocks = vi.hoisted(() => ({ state: {} as Record<string, unknown>, ask: vi.fn(), week: vi.fn() }));
vi.mock('../home/studioHomeRead', () => ({ studioWeekResource: () => ({ fetch: mocks.week }) }));
vi.mock('../lovable/context', () => ({ useReferenceStudio: () => mocks.state }));
vi.mock('./api', async original => ({ ...await original<typeof import('./api')>(), askStudioAI: mocks.ask }));
const activity = { id: 'R1', title: 'KBC Book Reading', type: 'reading', isQuiz: false, status: 'completed' as const,
  expectedHours: 1, actualHours: 1, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true };
const plan: WeeklyLearningDetail = { id: '42', modules: [{ id: 'M1', title: 'Project foundations' }],
  weeks: [{ id: 'slot:M1:2', moduleId: 'M1', weekId: 'W2', slotNumber: 2, weekNumber: 2, kind: 'live-session', title: 'Week 2 · Planning',
    startDate: '2026-12-01', endDate: '2026-12-07', status: 'current', progress: 50, completedActivities: 1, totalActivities: 2,
    attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] }],
  selectedWeek: { weekId: 'slot:M1:2', liveSession: null, summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 1, plannedOtjhHours: 2, untimedActivities: 0 },
    activities: [activity, { ...activity, id: 'A1', type: 'audio', title: 'Weekly podcast', status: 'not-started' }] } };
const points = { weeks: { W2: { moduleId: 'M1', points: [{ id: 'P2', title: 'Learning Point 2', componentIds: ['R1'] }] } } };
const action: AIAction = { kind: 'activity', componentId: 'R1', moduleId: 'M1', weekId: 'slot:M1:2', label: 'Open Reading Room' };
const citation: AISource = { id: 'S1', title: 'KBC Book Reading', pointId: 'P2', pointTitle: 'Risk controls', pointNumber: 2,
  reference: 'PDF page 3', moduleId: 'M1', weekId: 'slot:M1:2', physicalWeekId: 'W2', componentId: 'R1', action };
const memory = { current: new Map<string, number>() };
function state(kind = 'commercial') { return { identity: { kind, id: '42' }, weekly: { real: plan, loadError: null }, points: { data: points },
  moduleId: 'M1', weekId: 'slot:M1:2', scrollPositions: { current: {} } }; }
function Harness() {
  const location = useLocation();
  return <><div id="P2">Point target</div><output data-testid="location">{location.pathname}{location.search}{location.hash}</output>
    <StudioPageTimer memory={memory} scope="ai-test-week" paused={location.search.includes('activity=')} /><StudioAI /></>;
}
function view(path = '/studio/week/M1/slot%3AM1%3A2') { return render(<MemoryRouter initialEntries={[path]}><Harness /></MemoryRouter>); }
const open = () => fireEvent.click(screen.getByRole('button', { name: 'Ask Studio AI' }));
const submit = (text: string) => {
  fireEvent.change(screen.getByRole('textbox'), { target: { value: text } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
};

it.each(['allowed', 'denied', 'activity-open'])('verifies an explicitly requested different source week before navigating (%s)', async scenario => {
  const target = { ...plan.weeks[0], id: 'slot:M1:15', weekId: 'W12', slotNumber: 15, weekNumber: 15, title: 'Week 12 — Engagement' };
  const targetPlan = { ...plan, weeks: [...plan.weeks, target], selectedWeek: { ...plan.selectedWeek!, weekId: target.id } };
  mocks.state = { ...state(), weekly: { real: { ...plan, weeks: targetPlan.weeks }, loadError: null } };
  const source = { ...citation, title: 'The Missing Reply', weekId: target.id, physicalWeekId: 'W12', action: { ...action, weekId: target.id } };
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Capacity, meaning and authority [S1].' });
    receive({ type: 'done', actions: [], sources: [source] });
  });
  if (scenario === 'denied') mocks.week.mockRejectedValue(new Error('Not authorized'));
  else mocks.week.mockResolvedValue(targetPlan);
  view(`/studio/week/M1/slot%3AM1%3A2${scenario === 'activity-open' ? '?activity=R1' : ''}`);
  open(); submit(contentCases.teaching[0]);
  fireEvent.click(await screen.findByRole('button', { name: 'Open Resource: The Missing Reply' }));
  if (scenario === 'allowed') {
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/studio/week/M1/slot%3AM1%3A15?activity=R1'));
    expect(mocks.week).toHaveBeenCalledWith('commercial', '42', { moduleId: 'M1', preferCurrent: false, revalidate: true });
  } else if (scenario === 'denied') {
    expect(await screen.findByText(/source week could not be verified/)).toBeVisible();
    expect(screen.getByTestId('location')).not.toHaveTextContent('slot%3AM1%3A15');
  } else {
    expect(await screen.findByText(/Use the current activity’s Back or Close control first/)).toBeVisible();
    expect(mocks.week).not.toHaveBeenCalled();
  }
});
beforeEach(() => {
  mocks.state = state(); mocks.ask.mockReset(); mocks.week.mockReset(); memory.current.clear(); localStorage.clear();
  vi.stubGlobal('scrollTo', vi.fn()); vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Your assigned reading is complete.' }); receive({ type: 'done', actions: [action] });
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

it('renders the named-case answer and citations and retains teaching history for follow-ups', async () => {
  const question = contentCases.teaching[0];
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'The case describes three possible explanations [S1].' });
    receive({ type: 'done', actions: [], sources: [citation] });
  });
  view(); open(); submit(question);
  expect(await screen.findByText('[S1] KBC Book Reading')).toBeVisible();
  expect(screen.queryByText(/Suggested next activity/i)).not.toBeInTheDocument();
  expect(screen.getByTestId('location')).not.toHaveTextContent('activity=');
  await waitFor(() => expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled());
  submit('Could you give a practical example?');
  await waitFor(() => expect(mocks.ask).toHaveBeenCalledTimes(2));
  expect(mocks.ask.mock.calls[1][3]).toEqual([
    { role: 'user', content: question },
    { role: 'assistant', content: 'The case describes three possible explanations [S1].' },
    { role: 'user', content: 'Could you give a practical example?' },
  ]);
});

it('answers platform questions and follow-ups without a week or provider request', () => {
  mocks.state = { ...state(), weekly: { real: null, loadError: null } };
  view(); open(); submit('How can I access Tutor Conversation?');
  expect(screen.getByLabelText('Studio AI response')).toHaveTextContent('Listen as you read');
  expect(screen.getByLabelText('Studio AI response')).toHaveTextContent('feature still exists');
  submit('How do I open it?');
  expect(screen.getAllByLabelText('Studio AI response')).toHaveLength(2);
  expect(mocks.ask).not.toHaveBeenCalled();
  expect(screen.getByTestId('location')).not.toHaveTextContent('activity=');
});

it('treats an explicit Monthly Submission opening request as navigation without loading facts', () => {
  view(); open(); submit('Please open Monthly Submission');
  expect(mocks.ask).not.toHaveBeenCalled();
  expect(screen.getByLabelText('Studio AI response')).toHaveTextContent('Use the button below');
  expect(screen.queryByText('Monthly Submission for')).not.toBeInTheDocument();
  expect(screen.getByTestId('location')).toHaveTextContent('/studio/week/');
  fireEvent.click(screen.getByRole('button', { name: 'Open Assignments' }));
  expect(screen.getByTestId('location').textContent).toBe('/studio/assignments');
});

it('loads factual hours without a selected week and navigates only after explicit click', async () => {
  mocks.state = { ...state(), weekly: { real: null, loadError: null } };
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Your accepted hours are 5.' });
    receive({ type: 'done', actions: [], privateFacts: true, destinations: ['learning-record'] });
  });
  view('/studio'); open(); submit('What are my hours?');
  const button = await screen.findByRole('button', { name: 'Open Learning Record' });
  expect(mocks.ask.mock.calls[0][2]).toBeNull();
  expect(screen.getByTestId('location').textContent).toBe('/studio');
  fireEvent.click(button);
  expect(screen.getByTestId('location')).toHaveTextContent('/studio/learning-record');
});

it('excludes private fact turns from subsequent educational provider history', async () => {
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'PRIVATE COACH NAME AND HOURS' });
    receive({ type: 'done', actions: [], privateFacts: true, destinations: [] });
  });
  view(); open(); submit('Who is my coach?');
  await screen.findByText('PRIVATE COACH NAME AND HOURS');
  await waitFor(() => expect(screen.getByRole('textbox')).toBeEnabled());
  submit('Explain residual risk.');
  await waitFor(() => expect(mocks.ask).toHaveBeenCalledTimes(2));
  const history = mocks.ask.mock.calls[1][3];
  expect(history).toEqual([{ role: 'user', content: 'Explain residual risk.' }]);
});

it('retains only the factual question topic for month follow-ups', async () => {
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Accepted hours: 5.' });
    receive({ type: 'done', actions: [], privateFacts: true, destinations: [] });
  });
  view(); open(); submit('My monthly hours in 2026-12');
  await waitFor(() => expect(screen.getByRole('textbox')).toBeEnabled());
  submit('What about last month?');
  await waitFor(() => expect(mocks.ask).toHaveBeenCalledTimes(2));
  const history = JSON.stringify(mocks.ask.mock.calls[1][3]);
  expect(history).toContain('monthly hours'); expect(history).toContain('last month');
  expect(history).not.toContain('2026-12'); expect(history).not.toContain('Accepted hours');
});

it('keeps workspace navigation behind the open activity guard', async () => {
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Your meeting is scheduled.' });
    receive({ type: 'done', actions: [], privateFacts: true, destinations: ['calendar'] });
  });
  view('/studio/week/M1/slot%3AM1%3A2?activity=A1'); open(); submit('My MCM status');
  fireEvent.click(await screen.findByRole('button', { name: 'Open Calendar' }));
  expect(screen.getByRole('alert')).toHaveTextContent('Back or Close control');
  expect(screen.getByTestId('location')).toHaveTextContent('?activity=A1');
});

it('offers the verified Tutor Conversation Reading Room only after learner click', () => {
  const linked = { ...plan, selectedWeek: { ...plan.selectedWeek!, activities: [activity,
    { ...activity, id: 'A1', type: 'audio', sourceContentType: 'point_narrated', sourceReadingComponentIds: ['R1'] }] } };
  mocks.state = { ...state(), weekly: { real: linked, loadError: null }, points: { data: {
    weeks: { W2: { moduleId: 'M1', points: [{ id: 'P2', title: 'Learning Point 2', componentIds: ['R1', 'A1'] }] } } } } };
  view(); open(); submit('How can I access Tutor Conversation?');
  expect(mocks.ask).not.toHaveBeenCalled();
  expect(screen.getByTestId('location')).not.toHaveTextContent('activity=');
  fireEvent.click(screen.getByRole('button', { name: 'Open related Reading Room: KBC Book Reading' }));
  expect(screen.getByTestId('location')).toHaveTextContent('?activity=R1');
});

it('shows an existing control without activating booking, and rechecks stale controls', async () => {
  const book = vi.fn();
  const control = render(<button onClick={book}>Book MCM</button>);
  screen.getByRole('button', { name: 'Book MCM' }).scrollIntoView = vi.fn();
  view(); open(); submit('How do I book MCM?');
  fireEvent.click(screen.getByRole('button', { name: 'Show Book MCM' }));
  expect(book).not.toHaveBeenCalled(); expect(mocks.ask).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Book MCM' })).toHaveClass('studio-ai-target');
  await waitFor(() => expect(screen.getByRole('button', { name: 'Book MCM' }).scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' }));
  expect(screen.queryByRole('dialog', { name: 'Studio AI conversation' })).not.toBeInTheDocument();
  open(); control.unmount();
  fireEvent.click(screen.getByRole('button', { name: 'Show Book MCM' }));
  expect(screen.getByRole('alert')).toHaveTextContent('not available on the current screen');
});

it('renders exact source metadata and navigates through the existing Reading Room action', async () => {
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Residual risk remains after controls [S1].' });
    receive({ type: 'done', actions: [], sources: [citation] });
  });
  view(); open(); fireEvent.click(screen.getByRole('button', { name: 'Where is my KBC Book Reading?' }));
  const button = await screen.findByRole('button', { name: 'Open Resource: KBC Book Reading' });
  expect(screen.getByText('[S1] KBC Book Reading')).toBeVisible();
  expect(screen.getByText('Learning Point 2 · Risk controls · PDF page 3')).toBeVisible();
  expect(screen.getByTestId('location')).not.toHaveTextContent('activity=');
  fireEvent.click(button);
  expect(screen.getByTestId('location')).toHaveTextContent('?activity=R1');
});

it('does not expose citation actions on an interrupted answer', async () => {
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Partial answer [S1]' });
    throw new Error('Stream interrupted');
  });
  view(); open(); fireEvent.click(screen.getByRole('button', { name: 'Where is my KBC Book Reading?' }));
  await screen.findByRole('alert');
  expect(screen.queryByRole('button', { name: /^Open Resource:/ })).toBeNull();
});

it('rejects stale source actions and preserves an already-open activity', async () => {
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Source [S1]' }); receive({ type: 'done', actions: [], sources: [citation] });
  });
  view('/studio/week/M1/slot%3AM1%3A2?activity=A1'); open();
  fireEvent.click(screen.getByRole('button', { name: 'Where is my KBC Book Reading?' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Open Resource: KBC Book Reading' }));
  expect(screen.getByRole('alert')).toHaveTextContent('Your open work has been kept');
  expect(screen.getByTestId('location')).toHaveTextContent('?activity=A1');
  expect(aiDestination({ ...action, weekId: 'slot:M1:99' }, plan.weeks[0], plan.selectedWeek!, points)).toBeNull();
  expect(aiDestination({ ...action, kind: 'week', componentId: 'W2' }, plan.weeks[0], plan.selectedWeek!, points)).toBe('/studio/week/M1/slot%3AM1%3A2');
  expect(aiDestination({ ...action, kind: 'week', componentId: 'W99' }, plan.weeks[0], plan.selectedWeek!, points)).toBeNull();
});

it.each(['commercial', 'apprenticeship'])('uses selected canonical context and navigates only on click (%s)', async kind => {
  mocks.state = state(kind); view(); open();
  fireEvent.click(screen.getByRole('button', { name: 'Where is my KBC Book Reading?' }));
  await screen.findByRole('button', { name: 'Open Reading Room' });
  expect(mocks.ask.mock.calls[0].slice(0, 3)).toEqual([kind, '42', { moduleId: 'M1', weekId: 'slot:M1:2' }]);
  expect(screen.getByTestId('location')).not.toHaveTextContent('activity=');
  fireEvent.click(screen.getByRole('button', { name: 'Open Reading Room' }));
  expect(screen.getByTestId('location')).toHaveTextContent('?activity=R1');
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('minimizes without losing conversation, clears, and closes with focus recovery', async () => {
  view(); open(); fireEvent.click(screen.getByRole('button', { name: 'What should I study next?' }));
  await screen.findByText('Your assigned reading is complete.');
  fireEvent.click(screen.getByRole('button', { name: 'Minimize Studio AI' })); open();
  expect(screen.getByText('Your assigned reading is complete.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Clear conversation' }));
  expect(screen.queryByText('Your assigned reading is complete.')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /^Close Studio AI/ }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Ask Studio AI' })).toHaveFocus());
});

it.each(['commercial', 'apprenticeship'])('retains messages, sources, actions and follow-up history through repeated panel unmounts (%s)', async kind => {
  mocks.state = state(kind);
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Residual risk remains after controls [S1].' });
    receive({ type: 'done', actions: [action], sources: [citation] });
  });
  view(); open(); submit('Explain residual risk.');
  await screen.findByRole('button', { name: 'Open Resource: KBC Book Reading' });
  for (let cycle = 0; cycle < 3; cycle++) {
    for (const name of [/^Close Studio AI/, /^Minimize Studio AI$/]) {
      fireEvent.click(screen.getByRole('button', { name }));
      expect(screen.queryByRole('dialog', { name: 'Studio AI conversation' })).toBeNull();
      await waitFor(() => expect(screen.getByRole('button', { name: 'Ask Studio AI' })).toHaveFocus());
      open();
      expect(screen.getByText('Explain residual risk.')).toBeVisible();
      expect(screen.getByText('Residual risk remains after controls [S1].')).toBeVisible();
      expect(screen.getByText('[S1] KBC Book Reading')).toBeVisible();
      expect(screen.getByRole('button', { name: 'Open Reading Room' })).toBeVisible();
      expect(screen.getByRole('button', { name: 'Open Resource: KBC Book Reading' })).toBeVisible();
      expect(mocks.ask).toHaveBeenCalledTimes(1);
      expect(screen.getByTestId('location')).not.toHaveTextContent('activity=');
    }
  }
  submit('Give me a practical example.');
  await waitFor(() => expect(mocks.ask).toHaveBeenCalledTimes(2));
  expect(mocks.ask.mock.calls[1][3]).toEqual([
    { role: 'user', content: 'Explain residual risk.' },
    { role: 'assistant', content: 'Residual risk remains after controls [S1].' },
    { role: 'user', content: 'Give me a practical example.' },
  ]);
  fireEvent.click(screen.getByRole('button', { name: 'Clear conversation' }));
  expect(screen.queryByRole('article', { name: 'Studio AI response' })).toBeNull();
  expect(screen.queryByLabelText('Sources')).toBeNull();
  expect(screen.getByText('Try asking')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /^Close Studio AI/ })); open();
  expect(screen.getByText('Try asking')).toBeVisible();
});

it.each([/^Close Studio AI/, /^Minimize Studio AI$/])('keeps the active stream when hiding the panel with %s', async name => {
  let receive!: Parameters<typeof askStudioAI>[5]; let signal!: AbortSignal; let finish!: () => void;
  mocks.ask.mockImplementation((_kind, _id, _selection, _messages, currentSignal, onEvent) => {
    signal = currentSignal; receive = onEvent; return new Promise<void>(resolve => { finish = resolve; });
  });
  view(); open(); submit('Explain residual risk.');
  act(() => receive({ type: 'delta', text: 'Residual risk ' }));
  fireEvent.click(screen.getByRole('button', { name }));
  expect(screen.queryByRole('dialog')).toBeNull(); expect(signal.aborted).toBe(false);
  act(() => receive({ type: 'delta', text: 'remains after controls.' }));
  open();
  expect(screen.getByText('Residual risk remains after controls.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Stop' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name }));
  await act(async () => { receive({ type: 'done', actions: [action], sources: [citation] }); finish(); });
  open();
  expect(screen.getByRole('button', { name: 'Open Resource: KBC Book Reading' })).toBeVisible();
  expect(screen.getByRole('textbox')).toBeEnabled(); expect(signal.aborted).toBe(false);
  expect(mocks.ask).toHaveBeenCalledTimes(1);
});

it('shows API errors and retries without duplicating the question', async () => {
  mocks.ask.mockRejectedValueOnce(new Error('Provider unavailable'));
  view(); open(); fireEvent.click(screen.getByRole('button', { name: 'What should I study next?' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Provider unavailable');
  expect(screen.getByText('No answer received.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry question' }));
  await screen.findByText('Your assigned reading is complete.');
  expect(screen.getAllByText('What should I study next?')).toHaveLength(1);
});

it.each([['M1', 'slot:M1:3'], ['M2', 'slot:M2:1']])('cancels old requests and suppresses stale answers when switching to %s %s', async (moduleId, weekId) => {
  let receive!: Parameters<typeof askStudioAI>[5]; let signal!: AbortSignal;
  mocks.ask.mockImplementation((_kind, _id, _selection, _messages, currentSignal, onEvent) => {
    signal = currentSignal; receive = onEvent; return new Promise(() => undefined);
  });
  const page = view(); open(); fireEvent.click(screen.getByRole('button', { name: 'What should I study next?' }));
  mocks.state = { ...state(), moduleId, weekId };
  page.rerender(<MemoryRouter><Harness /></MemoryRouter>);
  expect(signal.aborted).toBe(true);
  act(() => receive({ type: 'delta', text: 'Stale private answer' }));
  expect(screen.queryByText('Stale private answer')).toBeNull();
  // Platform help remains usable while curriculum context is loading. Stale
  // learner actions/provider requests still cannot use the previous selection.
  expect(screen.getByRole('textbox')).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'What should I study next?' }));
  expect(mocks.ask).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('alert')).toHaveTextContent('Choose an assigned week');
  const changed = { ...plan, modules: [{ id: moduleId, title: 'New module' }],
    weeks: [{ ...plan.weeks[0], id: weekId, moduleId, slotNumber: Number(weekId.split(':').at(-1)) }],
    selectedWeek: { ...plan.selectedWeek!, weekId } };
  mocks.state = { ...state(), moduleId, weekId, weekly: { real: changed, loadError: null } };
  page.rerender(<MemoryRouter><Harness /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: 'What should I study next?' }));
  expect(mocks.ask.mock.calls.at(-1)?.[2]).toEqual({ moduleId, weekId });
});

it('preserves draft across a transient refresh and handles Escape after focus leaves the panel', () => {
  const page = view(); open();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'My unsent question' } });
  mocks.state = { ...state(), weekly: { real: null, loadError: null } };
  page.rerender(<MemoryRouter><Harness /></MemoryRouter>);
  expect(screen.getByRole('textbox')).toHaveValue('My unsent question');
  mocks.state = state(); page.rerender(<MemoryRouter><Harness /></MemoryRouter>);
  expect(screen.getByRole('textbox')).toHaveValue('My unsent question');
  fireEvent.keyDown(document, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('cancels on clear and Stop, handles streaming text, and never stores chat', async () => {
  let receive!: Parameters<typeof askStudioAI>[5]; let signal!: AbortSignal;
  mocks.ask.mockImplementation((_kind, _id, _selection, _messages, currentSignal, onEvent) => {
    signal = currentSignal; receive = onEvent; return new Promise(() => undefined);
  });
  view(); open(); fireEvent.click(screen.getByRole('button', { name: 'What should I study next?' }));
  act(() => receive({ type: 'delta', text: 'A partial answer' }));
  expect(screen.getByText('A partial answer')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Stop' })); expect(signal.aborted).toBe(true);
  expect(screen.getByRole('alert')).toHaveTextContent('Answer stopped');
  fireEvent.click(screen.getByRole('button', { name: 'Clear conversation' }));
  act(() => receive({ type: 'delta', text: 'Late answer' }));
  expect(screen.queryByText('Late answer')).toBeNull();
  expect(JSON.stringify({ ...localStorage })).not.toContain('partial answer');
});

it('keeps Page Time running during chat and pauses only after an activity action', async () => {
  vi.useFakeTimers(); view(); open();
  act(() => { vi.advanceTimersByTime(2000); });
  expect(screen.getByRole('timer')).toHaveTextContent('00:00:02');
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Where is my KBC Book Reading?' })); });
  act(() => { vi.advanceTimersByTime(1000); });
  expect(screen.getByRole('timer')).toHaveTextContent('00:00:03');
  fireEvent.click(screen.getByRole('button', { name: 'Open Reading Room' }));
  act(() => { vi.advanceTimersByTime(5000); });
  expect(screen.getByRole('timer')).toHaveTextContent('00:00:03');
  expect(screen.getByText('Paused')).toBeVisible();
});

it('rejects foreign, unavailable and stale navigation and resolves Points through existing groups', () => {
  const selected = plan.selectedWeek!;
  for (const change of [{ moduleId: 'M2' }, { weekId: 'slot:M1:4' }, { componentId: 'foreign' }])
    expect(aiDestination({ ...action, ...change }, plan.weeks[0], selected, points)).toBeNull();
  expect(aiDestination(action, plan.weeks[0], { ...selected, activities: [{ ...activity, contentAvailable: false }] }, points)).toBeNull();
  expect(aiDestination({ ...action, kind: 'point' }, plan.weeks[0], selected, points)).toContain('#P2');
});

it('honors a Point jump over saved scroll without starting an activity or pausing Page Time', async () => {
  const scroll = { current: { 'slot:M1:2': 777 } as Record<string, number> };
  mocks.state = { ...state(), scrollPositions: scroll };
  mocks.ask.mockImplementation(async (_kind, _id, _selection, _messages, _signal, receive) => {
    receive({ type: 'delta', text: 'Learning Point 2 is assigned.' });
    receive({ type: 'done', actions: [{ ...action, kind: 'point', label: 'Open Learning Point 2' }] });
  });
  view(); const jump = vi.fn(); document.getElementById('P2')!.scrollIntoView = jump;
  open(); fireEvent.click(screen.getByRole('button', { name: 'How do I open Learning Point 2?' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Open Learning Point 2' }));
  expect(screen.getByTestId('location')).toHaveTextContent('#P2');
  expect(screen.getByTestId('location')).not.toHaveTextContent('activity=');
  expect(scroll.current['slot:M1:2']).toBeUndefined();
  await waitFor(() => expect(jump).toHaveBeenCalledWith({ behavior: 'smooth' }));
  expect(screen.getByText('Running')).toBeVisible();
});

it('does not bypass an open activity’s unsaved-work and timing lifecycle', async () => {
  view('/studio/week/M1/slot%3AM1%3A2?activity=A1'); open();
  fireEvent.click(screen.getByRole('button', { name: 'Where is my KBC Book Reading?' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Open Reading Room' }));
  expect(screen.getByRole('alert')).toHaveTextContent('Back or Close control');
  expect(screen.getByTestId('location')).toHaveTextContent('?activity=A1');
  expect(screen.getByText('Paused')).toBeVisible();
  expect(mocks.ask.mock.calls[0][2]).toEqual({ moduleId: 'M1', weekId: 'slot:M1:2', activityId: 'A1' });
});
