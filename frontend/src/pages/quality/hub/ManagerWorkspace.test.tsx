import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useAuth } from '@/hooks/useAuth';
import { readLearnerJson } from '@/api/learnerRead';
import QualityHub from './page';
import { rubrics } from './previewData';

vi.mock('@/hooks/useAuth', () => ({ useAuth: vi.fn() }));
vi.mock('@/api/learnerRead', () => ({ readLearnerJson: vi.fn(), LEARNER_SOURCE_READ_TIMEOUT_MS: 180_000 }));
vi.mock('@/lib/personalLearning', () => ({ learningFetch: vi.fn().mockRejectedValue(new Error('Offline')) }));
const session = {
  id: 'synthetic-pr', kind: 'PR', learner: 'Synthetic Learner', coach: 'Coach A', programme: 'Example programme',
  date: '2026-10-05', endedLms: true, nativeLms: true, active: true, matched: true, state: 'Completed',
  version: rubrics.PR.version, old: null, answers: rubrics.PR.criteria.map((criterion, index) => ({
    id: criterion.id, score: index ? 5 : 1, rag: index ? 'green' : 'red', status: 'Test',
    explanation: 'Synthetic evidence', limitations: [], evidence: [],
  })),
};
const sources = {
  sessions: { sessions: [session, { ...session, id: 'older', date: '2026-09-30' },
    { ...session, id: 'future', endedLms: false }, { ...session, id: 'unassessed', answers: [] }], start: '2026-10-01', unmatched: [] },
  history: { history: [{ id: 'human-1', kind: 'PR', status: 'completed', date: '2026-09-02', coach: 'Coach A', metrics: [] },
    { id: 'human-2', kind: 'PR', status: 'draft', date: '2026-09-03', coach: 'Coach A', metrics: [] }] },
  calls: { calls: [{ id: 'call', employee: 'Synthetic Agent', line: 'Line 01', date: '2026-10-06', duration: '3:00',
    answered: true, rating: 'Bad', recordings: [{ rating: 'Bad' }, { rating: 'Good' }, { rating: 'Not rated' }] }] },
  teaching: { teaching: [] },
  feedback: { responses: [
    { id: 'negative', type: 'Lecture feedback', sentiment: 'Negative', tForm: false, date: '2026-10-06' },
    { id: 'positive', type: 'Lecture feedback', sentiment: 'Positive', tForm: false, date: '2026-10-06' },
    { id: 'excluded', sentiment: 'Negative', tForm: true, date: '2026-10-06' },
  ] },
  actions: { tickets: [{ id: 'ticket', title: 'Synthetic follow-up', status: 'Open' }], plans: [], findings: [], signed: [] },
};
function read(url: unknown) {
  if (url === '/coach_api/qms/hub/sessions/?scope=team') {
    const eligible = { ...session, date: '2026-12-15' };
    return Promise.resolve({ ...sources.sessions, sessions: [
      eligible, { ...eligible, id: 'second', kind: 'MCM', version: rubrics.MCM.version,
        answers: [{ ...eligible.answers[0], id: rubrics.MCM.criteria[0].id }] },
      session, { ...eligible, id: 'future', endedLms: false }, { ...eligible, id: 'pending', answers: [] },
    ] });
  }
  const key = String(url).split('/').filter(Boolean).at(-1) as keyof typeof sources;
  if (!sources[key]) return Promise.reject(new Error('Unexpected API request'));
  return Promise.resolve(sources[key]);
}
function LocationProbe() { return <output aria-label="Current route">{useLocation().search}</output>; }
function open(query = 'mode=manager') {
  render(<MemoryRouter initialEntries={['/workspace/quality-hub?' + query]}><QualityHub /><LocationProbe /></MemoryRouter>);
}
beforeEach(() => {
  vi.mocked(useAuth).mockReturnValue({ isInitialized: true, isAdmin: true, logout: vi.fn(),
    auth: { isAuthenticated: true, account: { role: 'admin', access: 'super-admin', displayName: 'Synthetic Admin' } },
  } as unknown as ReturnType<typeof useAuth>);
  vi.mocked(readLearnerJson).mockReset().mockImplementation(read as typeof readLearnerJson);
  // jsdom has no native dialog API; match the other Quality Hub dialog tests.
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
});

describe('Manager overview and navigation', () => {
  it('uses the shared LMS layout for the team with its own pages, mode and sign-out', async () => {
    open('mode=team');
    expect(screen.getByRole('complementary', { name: 'Quality Team navigation' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'IQA', level: 1 })).toBeVisible();
    const pages = within(screen.getByRole('navigation', { name: 'Quality Hub pages' }));
    expect(pages.getAllByRole('link').map(link => link.textContent)).toEqual(['IQA', 'Calls', 'Live Teaching', 'Feedback', 'Team tickets']);
    expect(pages.queryByRole('link', { name: 'Action Plans' })).toBeNull();
    expect(within(screen.getByRole('navigation', { name: 'Quality workspace' })).getByRole('link', { name: 'Quality Team' })).toHaveAttribute('aria-current', 'page');
    await screen.findByText('Completed AI reports');
    fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }));
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'Open navigation' }));
    fireEvent.click(pages.getByRole('link', { name: 'Calls' }));
    expect(screen.getByRole('button', { name: 'Open navigation' })).toHaveFocus();
    expect(await screen.findByRole('heading', { name: 'Engagement calls · review queue' })).toBeVisible();
    fireEvent.click(pages.getByRole('link', { name: 'Team tickets' }));
    expect(await screen.findByText('Synthetic follow-up')).toBeVisible();
    expect(screen.getByLabelText('Current route')).toHaveTextContent('mode=team&page=tickets');
    expect(screen.getAllByRole('button', { name: 'Sign out' })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(vi.mocked(useAuth).mock.results[0].value.logout).toHaveBeenCalledTimes(1);
  });

  it('opens teaching, feedback responses and findings from the team sidebar without switching workspaces', async () => {
    open('mode=team');
    await screen.findByText('Completed AI reports');
    const pages = within(screen.getByRole('navigation', { name: 'Quality Hub pages' }));
    fireEvent.click(pages.getByRole('link', { name: 'Live Teaching' }));
    expect(await screen.findByRole('heading', { name: 'Live Session Analysis' })).toBeVisible();
    expect(screen.getByLabelText('Current route')).toHaveTextContent('mode=team&page=teaching');
    fireEvent.click(pages.getByRole('link', { name: 'Feedback' }));
    expect(await screen.findByRole('heading', { name: 'Feedback responses' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'All completed 2' })).toBeVisible();
    fireEvent.click(screen.getByRole('link', { name: 'Internal findings' }));
    expect(await screen.findByText('No findings recorded.')).toBeVisible();
    expect(screen.getByLabelText('Current route')).toHaveTextContent('mode=team&page=feedback&tab=findings');
    expect(pages.getByRole('link', { name: 'Feedback' })).toHaveAttribute('aria-current', 'page');
  });

  it('keeps the team human checklist read-only while using the shared report layout', async () => {
    open(`mode=team&page=iqa&record=${session.id}&detail=human-review`);
    const report = within(await screen.findByRole('dialog'));
    expect(report.getByRole('heading', { name: 'Progress Review checklist' })).toBeVisible();
    expect(report.getByText('New Criteria reference only. Human ratings and sign-off are not connected in this view.')).toBeVisible();
    for (const radio of report.getAllByRole('radio')) expect(radio).toBeDisabled();
    for (const field of report.getAllByRole('textbox')) expect(field).toHaveAttribute('readonly');
  });

  it.each(['mode=team&page=calls', 'mode=manager&page=reports&tab=calls'])('keeps call filters and employee selection local while opening the correct evidence in %s', async route => {
    open(route + '&line=Line+01');
    const call = await screen.findByRole('link', { name: 'Open call call by Synthetic Agent' });
    expect(within(call).getByText('3 recordings')).toBeVisible();
    const employee = within(screen.getByRole('region', { name: 'Engagement employees' })).getByRole('button');
    expect(employee).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(employee);
    expect(employee).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Employee')).toHaveValue('Synthetic Agent');
    expect(screen.getByLabelText('Telephone line')).toHaveValue('Line 01');
    fireEvent.click(screen.getByRole('button', { name: 'Fewer filters (1)' }));
    expect(screen.getByLabelText('Telephone line')).not.toBeVisible();
    fireEvent.change(screen.getByLabelText('Answered'), { target: { value: 'false' } });
    expect(screen.getByRole('heading', { name: 'No matching records' })).toBeVisible();
    fireEvent.change(screen.getByLabelText('Answered'), { target: { value: 'true' } });
    fireEvent.click(screen.getByRole('button', { name: 'More filters (1)' }));
    expect(screen.getByLabelText('Telephone line')).toHaveValue('Line 01');
    fireEvent.click(employee);
    expect(screen.getByLabelText('Employee')).toHaveValue('');
    const requests = vi.mocked(readLearnerJson).mock.calls.length;
    fireEvent.click(screen.getByRole('link', { name: 'Open call call by Synthetic Agent' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(within(dialog.getByRole('article', { name: 'Recording 1' })).getByText('Bad', { exact: true })).toBeVisible();
    expect(screen.getByLabelText('Current route')).toHaveTextContent(route);
    expect(screen.getByLabelText('Current route')).toHaveTextContent('record=call&detail=summary');
    expect(vi.mocked(readLearnerJson).mock.calls).toHaveLength(requests);
  });

  it('keeps missing call details explicit and does not invent recordings or playback', async () => {
    const call = { ...sources.calls.calls[0], id: 'missing', employee: 'Example Agent', line: '',
      date: '', time: '', duration: '', answered: false, transcript: false, rating: 'Not rated', recordings: [] };
    vi.mocked(readLearnerJson).mockImplementation((url => String(url).endsWith('/calls/')
      ? Promise.resolve({ calls: [call] }) : read(url)) as typeof readLearnerJson);
    open('mode=team&page=calls');
    fireEvent.click(await screen.findByRole('link', { name: 'Open call missing by Example Agent' }));
    const dialog = within(await screen.findByRole('dialog', { name: 'Example Agent' }));
    for (const text of ['Call ID: missing', 'Not answered', 'Line unavailable', 'Date unavailable',
      'Time unavailable', 'Duration unavailable', 'Not started', '0 recordings']) {
      expect(dialog.getByText(text, { exact: true })).toBeVisible();
    }
    expect(dialog.getByRole('heading', { name: 'No linked recordings' })).toBeVisible();
    expect(dialog.queryByRole('button', { name: /Play/ })).toBeNull();
    expect(dialog.queryByRole('article')).toBeNull();
    fireEvent.click(dialog.getByRole('button', { name: 'Close record' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByLabelText('Current route')).not.toHaveTextContent('record=');
  });

  it('distinguishes available recordings from unanswered calls and keeps mixed AI ratings', async () => {
    const calls = [
      { ...sources.calls.calls[0], id: 'mixed', review: 'Not started', rating: 'Good, Bad', transcript: true,
        recordings: [{ rating: 'Good' }, { rating: 'Bad' }] },
      { ...sources.calls.calls[0], id: 'missed', employee: 'Second Agent', answered: false,
        review: 'Not started', rating: 'Not rated', transcript: false, recordings: [] },
    ];
    vi.mocked(readLearnerJson).mockImplementation((url => String(url).endsWith('/calls/')
      ? Promise.resolve({ calls }) : read(url)) as typeof readLearnerJson);
    open('mode=team&page=calls');
    const mixed = within(await screen.findByRole('link', { name: 'Open call mixed by Synthetic Agent' }));
    expect(mixed.getByText('2 recordings')).toBeVisible();
    expect(mixed.getByText('Transcript ready')).toBeVisible();
    expect(mixed.getByText('Good')).toBeVisible();
    expect(mixed.getByText('Bad')).toBeVisible();
    const missed = within(screen.getByRole('link', { name: 'Open call missed by Second Agent' }));
    expect(missed.getByText('Not answered')).toBeVisible();
    expect(missed.getByText('No recording')).toBeVisible();
    expect(missed.getByText('No transcript')).toBeVisible();
    expect(screen.getByLabelText('Telephone line')).not.toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'More filters' }));
    fireEvent.change(screen.getByLabelText('AI analysis'), { target: { value: 'Bad' } });
    expect(screen.getByRole('link', { name: 'Open call mixed by Synthetic Agent' })).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Open call missed by Second Agent' })).not.toBeInTheDocument();
  });
  it('opens Today, keeps its sources separate and uses the existing assessment scope', async () => {
    open();
    expect(screen.getByRole('heading', { name: 'Today', level: 1 })).toBeVisible();
    const pr = within(await screen.findByRole('article', { name: 'Progress reviews (PR)' }));
    expect(pr.getByText('of 1 completed reports include red criteria')).toBeInTheDocument();
    expect(pr.getByText('2 historical human reviews')).toBeInTheDocument();
    expect(pr.getByRole('link', { name: 'Open Progress reviews (PR)' })).toHaveAttribute('href',
      '/workspace/quality-hub?mode=manager&page=analytics&tab=ai&kind=PR&criteria=new&meetings=ended');
    expect(within(screen.getByRole('article', { name: 'Call quality' })).getByText('of 2 rated recordings are rated bad')).toBeVisible();
    expect(within(screen.getByRole('article', { name: 'Feedback' })).getByText('of 2 responses are classified negative')).toBeVisible();
    expect(readLearnerJson).toHaveBeenCalledTimes(6);
    expect(vi.mocked(readLearnerJson).mock.calls.every(([url]) => !String(url).includes('?id='))).toBe(true);
    vi.useFakeTimers();
    try {
      await act(async () => { vi.advanceTimersByTime(300_000); });
      expect(readLearnerJson).toHaveBeenCalledTimes(6);
    } finally { vi.useRealTimers(); }
  });

  it('retains available summaries when another source fails, without inventing zeroes or sample data', async () => {
    vi.mocked(readLearnerJson).mockImplementation((url => String(url).endsWith('/calls/') || String(url).endsWith('/actions/')
      ? Promise.reject(new Error('Unavailable')) : read(url)) as typeof readLearnerJson);
    open();
    expect(await screen.findByRole('alert')).toHaveTextContent('Some summaries could not be loaded');
    expect(within(screen.getByRole('article', { name: 'Call quality' })).getByRole('status')).toHaveTextContent('unavailable');
    expect(within(screen.getByRole('article', { name: 'Progress reviews (PR)' })).getByText('of 1 completed reports include red criteria')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Tickets: Unavailable' })).toBeVisible();
    expect(screen.queryByText('Sample Learner 01')).not.toBeInTheDocument();
  });

  it('keeps navigation usable when collapsed, closes the small-screen menu and retains mode switching', async () => {
    open();
    await screen.findByRole('article', { name: 'Progress reviews (PR)' });
    const nav = within(screen.getByRole('navigation', { name: 'Quality Hub pages' }));
    expect(nav.getAllByRole('link')).toHaveLength(8);
    fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }));
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(screen.getByRole('button', { name: 'Open navigation' }));
    fireEvent.click(nav.getByRole('link', { name: 'Tickets' }));
    expect(nav.getByRole('link', { name: 'Tickets' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('button', { name: 'Open navigation' })).toHaveFocus();
    expect(await screen.findByText('Synthetic follow-up')).toBeVisible();
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Quality workspace' })).getByRole('link', { name: 'Executive' }));
    expect(screen.queryByRole('complementary', { name: 'Quality Manager navigation' })).not.toBeInTheDocument();
  });

  it.each(['mode=manager&page=analytics', 'mode=team&page=iqa'])('preserves active filter values without extra requests in %s', async (route) => {
    open(route + '&coach=Coach+A&from=2026-10-01');
    await screen.findByText('Completed AI reports');
    expect(screen.getByLabelText('Coach')).toHaveValue('Coach A');
    fireEvent.click(screen.getByRole('button', { name: 'Fewer filters (2)' }));
    expect(screen.getByLabelText('Coach')).not.toBeVisible();
    fireEvent.change(screen.getByLabelText('Session type'), { target: { value: 'PR' } });
    fireEvent.click(screen.getByRole('button', { name: 'More filters (2)' }));
    expect(screen.getByLabelText('Coach')).toBeVisible();
    expect(screen.getByLabelText('Coach')).toHaveValue('Coach A');
    expect(screen.getByLabelText('Session from (UK date)')).toHaveValue('2026-10-01');
    expect(screen.getByLabelText('Session type')).toHaveValue('PR');
    expect(vi.mocked(readLearnerJson).mock.calls.map(([url]) => url)).toEqual(route.startsWith('mode=team')
      ? ['/coach_api/qms/hub/sessions/?scope=team']
      : ['/coach_api/qms/hub/sessions/', '/coach_api/qms/hub/actions/']);
  });

  it.each(['mode=manager&page=analytics', 'mode=team&page=iqa'])('applies and resets only the date range in %s', async route => {
    open(route + '&coach=Coach+A&from=2026-10-01&offset=10');
    await screen.findByText('Completed AI reports');
    const query = () => new URLSearchParams(screen.getByLabelText('Current route').textContent!);
    fireEvent.change(screen.getByLabelText('Session to (UK date)'), { target: { value: '2026-12-31' } });
    expect(query().has('to')).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Apply dates' }));
    expect(query().get('from')).toBe('2026-10-01');
    expect(query().get('to')).toBe('2026-12-31');
    expect(query().has('offset')).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Reset dates' }));
    expect(query().has('from')).toBe(false);
    expect(query().has('to')).toBe(false);
    expect(query().get('coach')).toBe('Coach A');
  });

  it('keeps the team IQA overview compact and its completed-report shortcut available', async () => {
    open('mode=team&page=iqa&kind=PR');
    await screen.findByText('Completed AI reports');
    expect(screen.getByRole('heading', { name: 'Session IQA', level: 2 })).toBeVisible();
    expect(screen.getByLabelText('Session type')).toBeVisible();
    expect(screen.getByLabelText('Search')).toBeVisible();
    expect(screen.queryByLabelText('Assessment criteria')).toBeNull();
    expect(screen.getByLabelText('Coach')).not.toBeVisible();
    expect(screen.getByRole('button', { name: 'More filters' })).toHaveAttribute('aria-expanded', 'false');
    const completed = screen.getByRole('link', { name: 'View all completed reports (2)' });
    expect(completed).toBeVisible();
    expect(completed).toHaveAttribute('href', '/workspace/quality-hub?mode=team&page=iqa&criteria=new&status=completed&meetings=any');
    const reports = () => within(screen.getByRole('heading', { name: 'Completed AI reports' }).closest('article')!);
    expect(reports().getByText('1')).toBeVisible();
    fireEvent.click(completed);
    expect(screen.getByLabelText('AI status')).toHaveValue('completed');
    expect(screen.getByLabelText('Meeting scope')).toHaveValue('any');
    expect(reports().getByText('2')).toBeVisible();
    expect(vi.mocked(readLearnerJson).mock.calls.map(([url]) => url)).toEqual(['/coach_api/qms/hub/sessions/?scope=team']);
  });

  it.each(['manager', 'team'])('filters feedback charts and keeps response details available in %s preview', mode => {
    render(<MemoryRouter initialEntries={[`/workspace/quality-hub?mode=${mode}&page=feedback`]}>
      <QualityHub preview /><LocationProbe />
    </MemoryRouter>);
    expect(screen.getByLabelText('Include (T) forms')).not.toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'More filters' }));
    fireEvent.click(screen.getByLabelText('Include (T) forms'));
    fireEvent.change(screen.getByLabelText('Classification'), { target: { value: 'Negative' } });
    fireEvent.click(screen.getByRole('button', { name: 'Fewer filters (2)' }));
    expect(screen.getByText('Show response details (5)')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Negative 5' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Lecture feedback' }));
    expect(screen.getByLabelText('Feedback type')).toHaveValue('Lecture feedback');
    expect(screen.getByText('Show response details (3)')).toBeVisible();
    expect(screen.getByRole('img', { name: 'Lecture feedback: Positive 0, Neutral 0, Negative 3' })).toBeVisible();
    fireEvent.click(screen.getByText('Show response details (3)'));
    expect(screen.getByRole('heading', { name: 'Completed response details' })).toBeVisible();
    expect(screen.getByLabelText('Current route')).toHaveTextContent('includeT=1');
    expect(readLearnerJson).not.toHaveBeenCalled();
  });

  it('starts meeting excerpts collapsed, toggles each list and preserves filtering and transcript jumps', async () => {
    const redCue = { id: 'red-cue', sessionId: session.id, sourceReference: 'transcript:example',
      speaker: 'Example learner', timestamp: '00:04:20', text: 'I need help with this agreed action.' };
    const greenCue = { ...redCue, id: 'green-cue', timestamp: '00:05:10', text: 'The completed work is in my portfolio.' };
    const foreignCue = { ...redCue, id: 'foreign-cue', sessionId: 'other-session', text: 'Unrelated meeting.' };
    const record = { ...session, transcript: true, answers: [
      { ...session.answers[0], evidence: [redCue, foreignCue] },
      { ...session.answers[1], evidence: [greenCue] },
    ], detail: { sessionId: session.id, transcript: [redCue, greenCue] } };
    vi.mocked(readLearnerJson).mockImplementation((url => String(url).endsWith('/sessions/')
      ? Promise.resolve({ ...sources.sessions, sessions: [record] }) : read(url)) as typeof readLearnerJson);
    open(`mode=manager&page=reports&record=${session.id}&detail=moments`);
    expect(await screen.findByText(redCue.text)).not.toBeVisible();
    const dialog = within(screen.getByRole('dialog'));
    expect(dialog.getByRole('button', { name: 'Play meeting recording' })).toBeDisabled();
    expect(dialog.getByText(greenCue.text)).not.toBeVisible();
    expect(dialog.queryByText(foreignCue.text)).toBeNull();
    const requests = vi.mocked(readLearnerJson).mock.calls.length;
    const redCard = within(dialog.getByText(redCue.text).closest('article')!);
    const greenCard = within(dialog.getByText(greenCue.text).closest('article')!);
    const toggle = redCard.getByRole('button', { name: /^Show 1 transcript excerpt for/ });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(dialog.getByText(redCue.text)).toBeVisible();
    expect(dialog.getByText(greenCue.text)).not.toBeVisible();
    fireEvent.click(greenCard.getByRole('button', { name: /^Show 1 transcript excerpt for/ }));
    expect(dialog.getByText(greenCue.text)).toBeVisible();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(dialog.getByText(redCue.text)).not.toBeVisible();
    fireEvent.click(dialog.getByRole('button', { name: 'Negative moments' }));
    expect(dialog.getByText(redCue.text)).not.toBeVisible();
    expect(dialog.queryByText(greenCue.text)).toBeNull();
    fireEvent.click(redCard.getByRole('button', { name: /^Show 1 transcript excerpt for/ }));
    expect(dialog.getByText(redCue.text)).toBeVisible();
    fireEvent.click(dialog.getByRole('button', { name: 'Transcript' }));
    expect(screen.getByLabelText('Current route')).toHaveTextContent('detail=transcript');
    expect(dialog.getByText(redCue.text).closest('article')).toHaveAttribute('data-selected', 'true');
    expect(readLearnerJson).toHaveBeenCalledTimes(requests);
  });

  it('shows unavailable playback and empty meeting evidence without fabricating content', async () => {
    vi.mocked(readLearnerJson).mockImplementation((url => String(url).endsWith('/sessions/')
      ? Promise.resolve({ ...sources.sessions, sessions: [{ ...session, answers: [] }] }) : read(url)) as typeof readLearnerJson);
    open(`mode=manager&page=reports&record=${session.id}&detail=moments`);
    expect(await screen.findByText('No criteria evidence is available in this report.')).toBeVisible();
    const dialog = within(screen.getByRole('dialog'));
    expect(dialog.getByRole('button', { name: 'Play meeting recording' })).toBeDisabled();
    expect(dialog.getByText('0 passages available')).toBeVisible();
    fireEvent.click(dialog.getByRole('button', { name: 'Negative moments' }));
    expect(dialog.getByText('No red criteria in this report.')).toBeVisible();
    fireEvent.click(dialog.getByRole('link', { name: 'Open transcript' }));
    expect(dialog.getByText('No transcript passages available in this report.')).toBeVisible();
  });
});
