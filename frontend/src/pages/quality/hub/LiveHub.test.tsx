import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useSearchParams } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readLearnerJson } from '@/api/learnerRead';
import { LiveHub } from './LiveHub';
import { hubLocation } from './location';
import { rubrics } from './previewData';

vi.mock('@/api/learnerRead', () => ({ readLearnerJson: vi.fn() }));
const fixture = {
  id: 'test',
  learner: 'Test Person',
  coach: 'Test Coach',
  matched: true,
  endedLms: true,
  active: true,
  programme: 'Test course',
  date: '2026-12-14',
  kind: 'PR',
  version: rubrics.PR.version,
  state: 'Completed',
  answers: rubrics.PR.criteria.map((c) => ({
    id: c.id,
    score: 5,
    status: 'Met',
    explanation: 'Reviewed cue',
    rag: 'green',
    limitations: [],
    evidence: [],
  })),
  old: { rag: 'amber', score: 3, version: 'v1', metrics: [['Legacy criterion', 'red']] },
};
const dataset = {
  sessions: [
    fixture,
    {
      ...fixture,
      id: 'early',
      date: '2026-09-30',
      learner: 'Previous Learner',
      state: 'Before October',
      answers: [],
    },
  ],
  start: '2026-10-01',
  unmatched: [],
  signed: [],
  history: [],
  tickets: [],
  plans: [],
  findings: [],
  teaching: [],
  responses: [],
  calls: [],
};
function RoutedHub() {
  const [params] = useSearchParams();
  const location = hubLocation(params, ['manager', 'executive', 'team'])!;
  return <LiveHub location={location} key={location.mode + location.page + location.tab} />;
}
function open(query = '') {
  render(
    <MemoryRouter initialEntries={['/?' + query]}>
      <RoutedHub />
    </MemoryRouter>,
  );
}
async function openTeachingDirectory() {
  open('mode=manager&page=teaching');
  expect(await screen.findByRole('heading', { name: 'Live Session Analysis' })).toBeVisible();
  expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute('aria-current', 'page');
  fireEvent.click(screen.getByRole('link', { name: 'Sessions' }));
  fireEvent.click(screen.getByRole('link', { name: /By instructor/ }));
}
beforeEach(() => {
  vi.mocked(readLearnerJson).mockReset().mockResolvedValue(dataset);
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute('open', '');
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute('open');
  };
});
describe('Quality Hub live reads', () => {
  it('loads Team IQA without waiting for the actions source', async () => {
    vi.mocked(readLearnerJson).mockResolvedValue({ sessions: [fixture], start: dataset.start, unmatched: [] });
    open('mode=team&page=iqa');
    expect(await screen.findByText('Test Person')).toBeVisible();
    expect(vi.mocked(readLearnerJson).mock.calls.map(([url]) => url)).toEqual(['/coach_api/qms/hub/sessions/?scope=team']);
  });
  it('bounds an unresponsive IQA request, retries in place and ignores the late result', async () => {
    vi.useFakeTimers();
    try {
      let finish!: (data: typeof dataset) => void;
      vi.mocked(readLearnerJson).mockReturnValueOnce(new Promise<typeof dataset>(resolve => { finish = resolve; }));
      open('mode=team&page=iqa&q=test');
      await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
      expect(screen.getByText(/Still waiting/)).toBeVisible();
      await act(async () => { await vi.advanceTimersByTimeAsync(25000); });
      expect(screen.getByRole('alert')).toHaveTextContent('took too long');
      expect(vi.mocked(readLearnerJson).mock.calls[0][1]?.signal?.aborted).toBe(true);
      await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retry sessions' })); });
      expect(vi.mocked(readLearnerJson).mock.calls[1][1]?.force).toBe(true);
      await act(async () => { finish({ ...dataset, sessions: [] }); });
      expect(screen.getByText('Test Person')).toBeVisible();
      expect(screen.getByLabelText('Search session list')).toHaveValue('test');
    } finally {
      vi.useRealTimers();
    }
  });
  it('allows retry after a malformed session response instead of leaving the loader on screen', async () => {
    vi.mocked(readLearnerJson).mockResolvedValueOnce({ sessions: [null], start: dataset.start });
    open('mode=team&page=iqa');
    fireEvent.click(await screen.findByRole('button', { name: 'Retry sessions' }));
    expect(await screen.findByText('Test Person')).toBeVisible();
  });
  it('limits Team IQA to actual UK starts from 14 December and ignores old criteria links', async () => {
    vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [
      fixture, { ...fixture, id: 'previous', learner: 'Earlier meeting', date: '2026-12-13' },
    ] });
    open('mode=team&page=iqa&criteria=old&record=previous&detail=ai-report');
    expect(await screen.findByText('Test Person')).toBeVisible();
    expect(screen.queryByText('Earlier meeting')).toBeNull();
    expect(screen.getByRole('dialog', { name: 'Record unavailable' })).toBeVisible();
    expect(vi.mocked(readLearnerJson).mock.calls.some(([url]) => url.includes('id=previous'))).toBe(false);
    expect(screen.queryByLabelText('Assessment criteria')).toBeNull();
    expect(screen.queryByText(/Old Criteria/)).toBeNull();
    expect(vi.mocked(readLearnerJson).mock.calls.some(([url]) => url.endsWith('/sessions/?scope=team'))).toBe(true);
  });
  it('plays verified positive, negative and AI report quotes on the original meeting clock', async () => {
    const cue = { id: 'C1', sessionId: 'test', sourceReference: 'source', text: 'Example quote', timestamp: '00:00:10.250' };
    const answers = [{ ...fixture.answers[0], rag: 'red', status: 'Not met', evidence: [cue, { ...cue, id: 'C2', text: 'Other quote' }] }];
    const passage = { quoteKey: 'positive', kind: 'positive_practice', start: 4050, end: 6000, quote: 'Extra time provided',
      categories: ['inclusiveness', 'reasonable_adjustments'] };
    vi.mocked(readLearnerJson).mockImplementation(async url => url.includes('session-moments') ?
      { sessionId: 'test', state: 'ready', clockKey: 'transcript', items: [passage] } : url.includes('session-recording') ?
      { sessionId: 'test', eventKey: 'event', parts: [{ recordingId: 'part', clockKey: 'transcript', offsetMs: 2000, durationMs: 3600000, cues: {
        C1: { ...cue, startMs: 12250 }, C2: { ...cue, sourceReference: 'other', startMs: 13000 },
      } }] } : { ...dataset, sessions: [{ ...fixture, answers }] });
    open('mode=team&page=iqa&criteria=old&record=test&detail=moments');
    const dialog = within(await screen.findByRole('dialog'));
    const video = await dialog.findByLabelText('Full meeting recording') as HTMLVideoElement;
    expect(video.src).toContain('coaching-recordings/recording?eventKey=event&recordingId=part&preview=1');
    Object.defineProperties(video, { duration: { value: 3600 }, readyState: { value: 1 } });
    video.play = vi.fn().mockResolvedValue(undefined);
    expect(dialog.queryByText('Criteria moments')).toBeNull();
    expect(dialog.getByRole('button', { name: 'Positive moments' })).toHaveAttribute('aria-pressed', 'true');
    expect(await dialog.findByRole('button', { name: 'All clips 1' })).toBeVisible();
    expect(dialog.getByRole('button', { name: 'Inclusiveness 1' })).toBeVisible();
    fireEvent.click(dialog.getByRole('button', { name: 'Reasonable adjustments 1' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Extra time provided' }));
    expect(video.currentTime).toBe(6.05);
    expect(video.play).toHaveBeenCalledOnce();
    vi.mocked(video.play).mockClear();
    fireEvent.click(dialog.getByRole('button', { name: 'Negative moments' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Example quote' }));
    expect(video.currentTime).toBe(12.25);
    expect(video.play).toHaveBeenCalledOnce();
    expect(dialog.queryByRole('button', { name: 'Other quote' })).toBeNull();
    expect(dialog.getAllByRole('button', { name: 'Transcript' })).toHaveLength(2);
    fireEvent.click(dialog.getByRole('link', { name: 'AI Report' }));
    expect(dialog.queryByText('View Old Criteria')).toBeNull();
    expect(dialog.getByText('Reviewed cue')).toBeVisible();
    expect(dialog.queryByRole('button', { name: 'Other quote' })).toBeNull();
    const report = within(dialog.getByRole('region', { name: 'Criteria moments' }));
    const reportPlayer = dialog.getByLabelText('Full meeting recording') as HTMLVideoElement;
    Object.defineProperty(reportPlayer, 'duration', { value: 3600 });
    reportPlayer.load = vi.fn();
    reportPlayer.play = vi.fn().mockResolvedValue(undefined);
    fireEvent.click(report.getByRole('button', { name: 'Example quote' }));
    fireEvent.loadedMetadata(reportPlayer);
    expect(reportPlayer.currentTime).toBe(12.25);
    expect(reportPlayer.play).toHaveBeenCalledOnce();
    expect(dialog.getByRole('link', { name: 'AI Report' })).toHaveAttribute('aria-current', 'page');
    expect(report.getAllByRole('button', { name: 'Transcript' })).toHaveLength(2);
    expect(dialog.queryByRole('button', { name: 'Positive moments' })).toBeNull();
  });
  it('does not seek across transcript revisions or turn untimed red criteria into playable incidents', async () => {
    const answers = [{ ...fixture.answers[0], rag: 'red', status: 'Not met' }, fixture.answers[1]];
    vi.mocked(readLearnerJson).mockImplementation(async url => url.includes('session-moments') ?
      { sessionId: 'test', state: 'ready', clockKey: 'old', items: [{ quoteKey: 'one', kind: 'explicit_praise',
        quote: 'Praise', categories: ['excellence'], start: 5000, end: 6500 }] } : url.includes('session-recording') ?
      { sessionId: 'test', eventKey: 'event', parts: [{ recordingId: 'part', cues: {}, clockKey: 'new',
        offsetMs: 0, durationMs: 30000 }] } : { ...dataset, sessions: [{ ...fixture, answers }] });
    open('mode=team&page=iqa&record=test&detail=moments');
    const dialog = within(await screen.findByRole('dialog'));
    expect(await dialog.findByText(/Video timing could not be verified/)).toBeVisible();
    expect(dialog.getByText('Praise')).toBeVisible();
    expect(dialog.queryByRole('button', { name: 'Praise' })).toBeNull();
    fireEvent.click(dialog.getByRole('button', { name: 'Negative moments' }));
    expect(dialog.getByText('No time-stamped passage for this criterion.')).toBeVisible();
    expect(dialog.queryByText(rubrics.PR.criteria[1].label)).toBeNull();
  });
  it.each(['manager', 'team'])('opens lecture calls and follows a shared call back to either lecture in %s', async mode => {
    const first = { id: 'one', tutor: 'Tutor A', title: 'Planning', programme: 'Course', group: 'G1',
      date: '2026-01-02', heldSeconds: 5400, score: 'Not analysed', learners: 10 };
    const second = { ...first, id: 'two', title: 'Delivery', date: '2026-01-03' };
    const call = { id: '123', employee: 'Test agent', date: '2026-01-04', time: '14:04', duration: '2:02',
      answered: true, line: 'Line 01', rating: 'Good', recordings: [] };
    vi.mocked(readLearnerJson).mockImplementation(async url => {
      if (String(url).endsWith('/lecture-calls/')) return { lectureCalls: [{ ...call, lectures: [first, second] }] };
      if (String(url).endsWith('/calls/')) return { calls: [call, { ...call, id: '456' }] };
      if (String(url).endsWith('/actions/')) return { signed: [] };
      if (String(url).includes('/lecture/?')) return { id: 'one', state: 'Needs review', criteria: [] };
      return { teaching: [first, second, { ...first, title: 'Unlinked', id: 'three' }] };
    });
    open(`mode=${mode}&page=teaching&list=sessions`);
    fireEvent.click(await screen.findByRole('button', { name: 'With calls 2' }));
    expect(screen.queryByRole('button', { name: /Unlinked/ })).toBeNull();
    fireEvent.click(screen.getAllByRole('link', { name: 'Open calls (1)' })[0]);
    const modal = within(await screen.findByRole('dialog', { name: 'Delivery' }));
    expect(modal.getByRole('link', { name: 'Calls (1)' })).toHaveAttribute('aria-current', 'page');
    expect(modal.getByText('Verified attendance link')).toBeVisible();
    expect(modal.getByText('2 lectures')).toBeVisible();
    expect(modal.queryByRole('button', { name: /Play/ })).toBeNull();
    expect(vi.mocked(readLearnerJson).mock.calls.some(([url]) => url.endsWith('/calls/'))).toBe(false);
    fireEvent.click(modal.getByRole('button', { name: 'Preview call' }));
    expect(await modal.findByText('No linked recordings')).toBeVisible();
    expect(modal.getByText('Human review: Not started')).toBeVisible();
    expect(modal.getByRole('link', { name: 'Calls (1)' })).toHaveAttribute('aria-current', 'page');
    fireEvent.click(modal.getByRole('button', { name: 'Hide preview' }));
    expect(modal.queryByText('No linked recordings')).toBeNull();
    fireEvent.click(modal.getByRole('link', { name: 'Open call review' }));
    const callDetail = within(await screen.findByRole('dialog', { name: 'Test agent' }));
    expect(callDetail.getByText('Call ID: 123')).toBeVisible();
    expect(callDetail.getByText('Answered', { exact: true })).toBeVisible();
    expect(screen.getByRole('checkbox', { name: /Live Teaching only \(1\)/ })).toBeChecked();
    expect(screen.queryByRole('link', { name: 'Open call 456 by Test agent' })).toBeNull();
    const review = within(screen.getByRole('dialog'));
    expect(review.getByRole('link', { name: /Delivery/ })).toBeVisible();
    expect(review.getByRole('link', { name: /Planning/ })).toHaveAttribute('href', `/?mode=${mode}&page=teaching&list=sessions&detail=calls&record=one`);
    fireEvent.click(review.getByRole('link', { name: /Planning/ }));
    const back = within(await screen.findByRole('dialog', { name: 'Planning' }));
    expect(back.getByText('Test agent')).toBeVisible();
    fireEvent.click(back.getByRole('link', { name: 'Summary' }));
    expect(await back.findByText('Needs review')).toBeVisible();
  });

  it('retries inline previews and shows only the selected verified call without reloading the queue', async () => {
    const lesson = { id: 'lesson', title: 'Planning', tutor: 'Tutor', programme: 'Course', group: 'G1',
      date: '2026-01-02', heldSeconds: 5400, score: 'Not analysed', learners: 10 };
    const call = { id: '123', employee: 'Test agent', answered: true, date: '2026-01-02', duration: '0:25',
      lectures: [lesson], line: 'Line 01' };
    const second = { ...call, id: '456', employee: 'Second agent' };
    let reads = 0;
    vi.mocked(readLearnerJson).mockImplementation(async url => {
      if (url.endsWith('/lecture-calls/')) return { lectureCalls: [call, second] };
      if (url.endsWith('/actions/')) return { signed: [{ source_type: 'engagement_call', source_id: '123' }] };
      if (url.endsWith('/calls/')) {
        if (++reads === 1) throw new Error('Offline');
        return { calls: [
          { ...second, recordings: [{ rating: 'Bad' }] },
          { ...call, recordings: [{ rating: 'Excellent', transcript: 'ready' }, { score: 4 }] },
          { ...call, id: 'other', recordings: [{ rating: 'Good' }] },
        ] };
      }
      return { teaching: [lesson] };
    });
    open('mode=team&page=teaching&record=lesson&detail=calls');
    const modal = within(await screen.findByRole('dialog', { name: 'Planning' }));
    const [firstToggle, secondToggle] = await modal.findAllByRole('button', { name: 'Preview call' });
    fireEvent.click(firstToggle);
    expect(await modal.findByRole('alert')).toHaveTextContent('Call details unavailable');
    fireEvent.click(modal.getByRole('button', { name: 'Retry preview' }));
    expect(await modal.findByText('Excellent')).toBeVisible();
    expect(modal.getByText('Ready')).toBeVisible();
    expect(modal.getByText('4').parentElement).toHaveTextContent('4 / 5');
    expect(modal.getByText('Human review: Signed')).toBeVisible();
    expect(modal.queryByText('Bad')).toBeNull();
    expect(modal.queryByText('Good')).toBeNull();
    fireEvent.click(secondToggle);
    expect(firstToggle).toHaveAttribute('aria-expanded', 'false');
    expect(modal.queryByText('Excellent')).toBeNull();
    expect(modal.getByText('Bad')).toBeVisible();
    expect(modal.getByText('Human review: Not started')).toBeVisible();
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    expect(reads).toBe(2);
  });

  it('recovers lecture calls independently when the directory fails and rejects other lectures', async () => {
    const lesson = { id: 'one', tutor: 'Tutor', title: 'Planning', programme: 'Course', group: 'G1',
      date: '2026-01-02', heldSeconds: 5400, score: 'Not analysed', learners: 10 };
    const call = { id: '123', employee: 'Test agent', date: '2026-01-04', duration: '0:25', answered: true };
    let attempts = 0;
    vi.mocked(readLearnerJson).mockImplementation(async url => {
      if (url.endsWith('/lecture-calls/')) throw new Error('Directory offline');
      if (url.endsWith('/lecture-calls/?id=one')) {
        attempts++;
        if (attempts === 1) return { lectureCalls: null };
        return { lectureCalls: [{ ...call, lectures: [{ id: attempts === 2 ? 'other' : 'one' }] }] };
      }
      return { teaching: [lesson] };
    });
    open('mode=manager&page=teaching&record=one&detail=calls');
    const modal = within(await screen.findByRole('dialog'));
    fireEvent.click(await modal.findByRole('button', { name: 'Retry calls' }));
    expect(await modal.findByRole('button', { name: 'Retry calls' })).toBeVisible();
    expect(modal.queryByText('Test agent')).toBeNull();
    expect(modal.queryByText(/No verified calls/)).toBeNull();
    fireEvent.click(modal.getByRole('button', { name: 'Retry calls' }));
    expect(await modal.findByText('Test agent')).toBeVisible();
    expect(modal.getByRole('link', { name: 'Calls (1)' })).toHaveAttribute('aria-current', 'page');
    expect(modal.getByText(/0:25/)).toBeVisible();
    expect(attempts).toBe(3);
  });

  it('does not recheck an empty verified directory', async () => {
    vi.mocked(readLearnerJson).mockImplementation(async url => url.endsWith('/lecture-calls/')
      ? { lectureCalls: [] } : { teaching: [{ id: 'one', title: 'Planning', date: '2026-01-02', tutor: 'Tutor',
        programme: 'Course', group: 'G1', score: 'Not analysed', learners: 10 }] });
    open('mode=manager&page=teaching&record=one&detail=calls');
    expect(await screen.findByText('No verified calls linked to this lecture.')).toBeVisible();
    expect(vi.mocked(readLearnerJson).mock.calls.some(([url]) => url.includes('/lecture-calls/?'))).toBe(false);
  });

  it('keeps the team queue usable when attendance links cannot be verified', async () => {
    vi.mocked(readLearnerJson).mockImplementation(async url => {
      if (String(url).endsWith('/lecture-calls/')) throw new Error('Offline');
      return { signed: [], calls: [{ id: '123', employee: 'Test agent', date: '2026-01-04', line: 'Line 01',
        duration: '2:02', answered: true, rating: 'Good', recordings: [] }] };
    });
    open('mode=team&page=calls&lectureCalls=1');
    expect(await screen.findByText(/Live Teaching links are unavailable/)).toBeVisible();
    expect(screen.queryByText('0 calls')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(screen.getByRole('link', { name: 'Open call 123 by Test agent' })).toBeVisible();
    expect(screen.getByText('Call ID: 123')).toBeVisible();
  });

  it('counts held sessions and opens only verified Red and Not Met findings at their source', async () => {
    const base = { title: 'Workshop', programme: 'Programme', group: 'Group', tutor: 'Tutor A',
      date: '2026-01-02', heldSeconds: 5400, score: 'Completed', learners: 10, recordingLinked: true };
    const teaching = [
      { ...base, id: 'one', unified: true },
      { ...base, id: 'two', tutor: 'Tutor B', score: 'Not analysed' },
      { ...base, id: 'future', date: '2099-01-01', heldSeconds: null },
    ];
    vi.mocked(readLearnerJson).mockImplementation(async url => String(url).includes('/lecture/?id=one')
      ? { id: 'one', state: 'Completed', criteria: [
        { id: 'plan', title: 'Structure', source: 'Observation', rating: 'Red', descriptors: {} },
        { id: 'duration', title: 'Short session', source: 'Measured', rating: 'Not Met', descriptors: {} },
        { id: 'discussion', title: 'Discussion', source: 'Observation', rating: 'Amber', descriptors: {} },
      ] } : { teaching });
    open('mode=manager&page=teaching');
    expect((await screen.findByText('of 1 verified')).closest('article')).toHaveTextContent('1 of 1 verified');
    expect(screen.getByText(/of 2 held · 50%/)).toBeVisible();
    expect(screen.getByText('AI average unavailable')).toBeVisible();
    fireEvent.click(screen.getByRole('link', { name: /All quality concerns/ }));
    expect(screen.getByRole('button', { name: 'All findings 2' })).toBeVisible();
    expect(screen.getByText('Red · AI observation')).toBeVisible();
    expect(screen.getByText('Not Met · Measured timing')).toBeVisible();
    expect(screen.queryByText('Discussion')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Measured timing 1' }));
    fireEvent.click(screen.getByRole('link', { name: 'Open session' }));
    expect((await screen.findByText('Short session', { selector: 'strong' })).closest('details')).toHaveAttribute('open');
    fireEvent.click(screen.getByRole('button', { name: 'Close record' }));
    expect(screen.getByRole('button', { name: 'Measured timing 1' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('link', { name: 'Instructors' }));
    fireEvent.click(screen.getAllByRole('link', { name: 'View sessions' })[0]);
    expect(screen.getByText(/1 session held, newest/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
    expect(screen.getByText(/2 sessions held, newest/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Needs attention 1' }));
    expect(screen.getByText(/1 session held, newest/)).toBeVisible();
    expect(screen.getByRole('button', { name: /Tutor A.*2 concerns to review/ })).toBeVisible();
    expect(screen.queryByRole('button', { name: /Tutor B/ })).toBeNull();
  });

  it('browses instructor coverage and UK lecture times without losing selection on close', async () => {
    const base = { programme: 'Course', group: 'Group', tutor: 'Tutor A', date: '2026-07-01',
      heldSeconds: 5400, score: 'Not analysed', learners: 10, recordingLinked: true };
    const teaching = [
      { ...base, id: 'morning', title: 'Morning class', actualStart: '2026-07-01T08:30:00Z' },
      { ...base, id: 'late', title: 'Late class', score: 'completed', actualStart: '2026-07-01T13:00:00Z' },
      { ...base, id: 'other', title: 'Other subject', tutor: 'Tutor B' },
    ];
    vi.mocked(readLearnerJson).mockImplementation(async url => String(url).includes('/lecture/')
      ? { id: 'morning', state: 'Needs review', criteria: [] } : { teaching });
    open('mode=manager&page=teaching&list=instructors');
    const filter = await screen.findByRole('searchbox', { name: 'Search instructors' });
    fireEvent.change(filter, { target: { value: 'Tutor A' } });
    const card = screen.getByRole('article');
    expect(card).toHaveTextContent('1 of 2 analysed · 50%');
    fireEvent.click(within(card).getByRole('link', { name: 'View sessions' }));
    expect(screen.getByRole('heading', { name: 'Wednesday, 1 July 2026' })).toBeVisible();
    expect(screen.getByRole('button', { name: /14:00.*Late class/ })).toHaveAttribute('aria-pressed', 'true');
    const search = screen.getByRole('searchbox', { name: 'Search sessions' });
    fireEvent.change(search, { target: { value: 'class' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort by' }), { target: { value: 'Earliest first' } });
    const morning = screen.getByRole('button', { name: /09:30.*Morning class/ });
    expect(morning).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: /14:00.*Late class/ }));
    expect(morning).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(morning);
    const selected = screen.getAllByRole('complementary', { name: 'Selected session' })[0];
    fireEvent.click(within(selected).getByRole('link', { name: 'Open lecture' }));
    expect(await screen.findByRole('dialog')).toHaveTextContent('Morning class');
    fireEvent.click(screen.getByRole('button', { name: 'Close record' }));
    expect(search).toHaveValue('class');
    expect(morning).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByText(/2 sessions held, oldest/)).toBeVisible();
  });

  it('keeps an unverified saved assessment distinct from a report without concerns', async () => {
    vi.mocked(readLearnerJson).mockImplementation(async url => String(url).includes('/lecture/')
      ? { id: 'old', state: 'Needs review', criteria: [] }
      : { teaching: [{ id: 'old', tutor: 'Tutor', programme: 'Course', title: 'Class', score: 'Completed',
        unified: true, heldSeconds: 7200, date: '2026-01-20' }] });
    open('mode=manager&page=teaching');
    expect(await screen.findByRole('alert')).toHaveTextContent('Findings are incomplete');
    expect(screen.queryByText(/No Red or Not Met/)).toBeNull();
  });
  it('includes today in UK time and keeps the upcoming tab when filters are cleared', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date('2026-06-30T23:10:00Z'));
      const lecture = { title: 'Workshop', tutor: 'Test Tutor', group: 'Test group', programme: 'Course', score: 'Not analysed', learners: 0 };
      vi.mocked(readLearnerJson).mockResolvedValue({ teaching: [
        { ...lecture, id: 'today', date: '2026-07-01' },
        { ...lecture, id: 'tomorrow', date: '2026-07-02', tutor: 'Tomorrow Tutor' },
      ] });
      await openTeachingDirectory();
      expect(await screen.findByText('Test Tutor', { selector: 'strong' })).toBeVisible();
      expect(screen.queryByText('Tomorrow Tutor', { selector: 'strong' })).toBeNull();
      fireEvent.click(screen.getByRole('link', { name: /Upcoming 1/ }));
      fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'missing' } });
      fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
      expect(screen.getByText(/No matching lectures/)).toBeVisible();
      fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
      expect(screen.getByText('Tomorrow Tutor', { selector: 'strong' })).toBeVisible();
    } finally {
      vi.useRealTimers();
    }
  });

  it('groups lectures by tutor, orders each period and preserves the expanded tutor and filters', async () => {
    const base = { title: 'Workshop', tutor: 'Test Tutor', tutorKey: 'one', programme: 'Course',
      group: 'Group', score: 'Not analysed', learners: 5 };
    const teaching = [
      { ...base, id: 'late', date: '2099-10-10' },
      { ...base, id: 'old', date: '2020-10-01' },
      { ...base, id: 'other', date: '2020-10-02', tutorKey: 'two' },
      { ...base, id: 'recent', date: '2020-10-03', tutor: 'Dr Test Tutor' },
      { ...base, id: 'soon', date: '2099-10-01' },
      { ...base, id: 'unknown', date: null, tutor: null, tutorKey: null },
    ];
    vi.mocked(readLearnerJson).mockImplementation(async (url) =>
      String(url).includes('/lecture/?id=recent') ? { id: 'recent', state: 'Needs review', criteria: [] } : { teaching });
    await openTeachingDirectory();
    const past = await screen.findByRole('link', { name: /Today & past 3/ });
    expect(past).toHaveAttribute('aria-current', 'page');
    expect(screen.getAllByText(/^1 session$/)).toHaveLength(1);
    fireEvent.click(screen.getByText('Dr Test Tutor', { selector: 'strong' }));
    const lectures = await screen.findAllByRole('link', { name: /Open lecture/ });
    expect(lectures).toHaveLength(2);
    expect(lectures[0]).toHaveAttribute('href', expect.stringContaining('record=recent'));
    const search = screen.getByRole('searchbox');
    fireEvent.change(search, { target: { value: 'Workshop' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    fireEvent.click(screen.getAllByRole('link', { name: /Open lecture/ })[0]);
    expect(await screen.findByText('Needs review')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Close record' }));
    expect(screen.getByRole('searchbox')).toHaveValue('Workshop');
    expect(screen.getByText('Dr Test Tutor', { selector: 'strong' }).closest('details')).toHaveAttribute('open');
    fireEvent.click(screen.getByRole('link', { name: /Upcoming 2/ }));
    fireEvent.click(screen.getByText('Test Tutor', { selector: 'strong' }));
    const upcoming = await screen.findAllByRole('link', { name: /Open lecture/ });
    expect(upcoming[0]).toHaveAttribute('href', expect.stringContaining('record=soon'));
    fireEvent.click(screen.getByRole('link', { name: /Date unavailable 1/ }));
    expect(screen.getByText('Tutor not recorded', { selector: 'strong' })).toBeVisible();
  });

  it('opens only unified lecture reports and displays evidence relative to the transcript', async () => {
    const lecture = { id: 'one', title: 'Workshop', programme: 'Course', tutor: 'Sample Tutor',
      group: 'Group', date: '2020-10-01', score: 'Completed', learners: 5 };
    vi.mocked(readLearnerJson).mockImplementation(async (url) => String(url).includes('/lecture/?id=one')
      ? { id: 'one', state: 'Completed', minutes: 126, reason: 'Saved observations',
        participation: { spoke: 2, attended: 4, percent: 50 },
        criteria: [{ id: 'criterion-1', title: 'Plan and structure', source: 'Observation',
          descriptors: { Gold: 'Clear objectives' }, rating: 'Gold', reason: 'Strong progression.',
          clips: [{ start: 65.2, end: 71.6, speaker: 'Sample Tutor', text: 'Let’s review the objectives.' },
            { start: 77, end: 82 }] }] }
      : { teaching: [{ ...lecture, unified: true }, { ...lecture, id: 'legacy' }] });
    await openTeachingDirectory();
    fireEvent.click(await screen.findByRole('link', { name: /Unified reports 1/ }));
    fireEvent.click(screen.getByText('Sample Tutor', { selector: 'strong' }));
    fireEvent.click(await screen.findByRole('link', { name: /View report/ }));
    expect(await screen.findByText('2 of 4 (50%)')).toBeVisible();
    fireEvent.click(screen.getByText('Plan and structure'));
    expect(screen.getByText(/00:01:05 – 00:01:11/)).toBeVisible();
    expect(screen.getByText('Let’s review the objectives.')).toBeVisible();
    expect(screen.getByText(/Sample Tutor · 00:01:05/)).toBeVisible();
    expect(screen.getByText('Transcript excerpt unavailable')).toBeVisible();
    expect(vi.mocked(readLearnerJson).mock.calls.some(([url]) =>
      String(url).includes('/lecture/?id=one&evidence=1'))).toBe(true);
    expect(screen.getByText(/Strong progression/)).toBeVisible();
    const modal = within(screen.getByRole('dialog'));
    expect(modal.getByRole('link', { name: 'AI Report' })).toHaveAttribute('aria-current', 'page');
    expect(modal.getByText('1 of 1 criteria assessed')).toBeVisible();
    expect(modal.getByText('Clear objectives')).not.toBeVisible();
    fireEvent.click(modal.getByText('Evidence guidance'));
    expect(modal.getByText('Clear objectives')).toBeVisible();
    expect(modal.getByRole('button', { name: 'Export PDF' })).toBeVisible();
    vi.mocked(readLearnerJson).mockResolvedValueOnce({
      id: 'one', state: 'Needs review', reason: 'Evidence changed', criteria: [],
    });
    fireEvent.click(modal.getByRole('button', { name: 'Refresh report' }));
    expect(await modal.findByText('Evidence changed')).toBeVisible();
    expect(modal.queryByText(/Strong progression/)).toBeNull();
    expect(modal.queryByText('Let’s review the objectives.')).toBeNull();
    fireEvent.click(modal.getByRole('link', { name: 'Summary' }));
    expect(modal.getByText('Lecture summary')).toBeVisible();
  });

  it('compares actual Teams time with transcript cues without using the call for grading', async () => {
    const lesson = { id: 'timing', title: 'Workshop', programme: 'Course', tutor: 'Tutor',
      group: 'Group', date: '2025-07-15', score: 'Completed', learners: 5 };
    vi.mocked(readLearnerJson).mockImplementation(async (url) => String(url).includes('/lecture/?id=timing')
      ? { id: 'timing', state: 'Completed', minutes: 87, criteria: [],
        scheduledStart: '2025-07-15T11:00:00Z', scheduledEnd: '2025-07-15T13:00:00Z',
        actualStart: '2025-07-15T10:00:21.610Z', actualEnd: '2025-07-15T12:27:57.067Z',
        first: '2025-07-15T11:00:38.550Z', last: '2025-07-15T12:27:54.012Z' }
      : { teaching: [lesson] });
    open('mode=manager&page=teaching&record=timing');
    expect(await screen.findByText('2h 27m 35s')).toBeVisible();
    expect(screen.getByText('12:00:00 – 14:00:00 UK')).toBeVisible();
    expect(screen.getByText('Opened 59m 38s before scheduled start')).toBeVisible();
    expect(screen.getByText('Closed 32m 2s before scheduled end')).toBeVisible();
    expect(screen.getByText('First cue 38s after scheduled start')).toBeVisible();
    expect(screen.getByText('Last cue 32m 5s before scheduled end')).toBeVisible();
    expect(screen.getByText('11:00:21 – 13:27:57 UK')).toBeVisible();
    expect(screen.getByText('1h 27m 15s')).toBeVisible();
    expect(screen.getByText('12:00:38 – 13:27:54 UK')).toBeVisible();
    expect(screen.getByText('1h 00m 16s')).toBeVisible();
    expect(screen.getByText(/Duration and punctuality are based on the first and last transcript cues/)).toBeVisible();
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('link', { name: 'AI Report' }));
    expect(screen.getByText('First cue 38s after scheduled start')).toBeVisible();
  });

  it('flags non-overlapping times without inferring a missing schedule or a cue delay', async () => {
    const lesson = { id: 'mismatch', title: 'Workshop', programme: 'Course', tutor: 'Tutor',
      group: 'Group', date: '2025-07-15', score: 'Not analysed', learners: 5 };
    vi.mocked(readLearnerJson).mockImplementation(async url => String(url).includes('/lecture/?id=mismatch')
      ? { id: 'mismatch', state: 'Needs review', criteria: [],
        actualStart: '2025-07-15T10:00:00Z', actualEnd: '2025-07-15T11:00:00Z',
        first: '2025-07-15T12:00:00Z', last: '2025-07-15T13:00:00Z' }
      : { teaching: [lesson] });
    open('mode=manager&page=teaching&record=mismatch');
    expect(await screen.findByText(/meeting and transcript times do not overlap/)).toBeVisible();
    expect(screen.queryByText('Scheduled lecture')).toBeNull();
    expect(screen.queryByText(/after the meeting started/)).toBeNull();
  });

  it('shows one whole-class checklist and keeps participation separate from grading', async () => {
    const lesson = { id: 'demo1', title: 'Test lecture', programme: 'Course', tutor: 'Tutor',
      group: 'Group', date: '2026-10-01', score: 'Not analysed', learners: 5 };
    vi.mocked(readLearnerJson).mockImplementation(async (url) => {
      if (String(url).includes('/lecture/?id=demo1')) return {
        id: 'demo1', state: 'Timing assessed', reason: 'Observation pending', minutes: 100,
        participation: { spoke: 3, attended: 4, percent: 75 },
        criteria: [
          { id: 'criterion-3', title: 'Participation and challenge', source: 'Observation',
            descriptors: { Gold: 'Sustained challenge' }, rating: null },
          { id: 'duration', title: 'Session duration', source: 'Measured',
            descriptors: { 'Partially Met': '95 to 104 minutes.' }, rating: 'Partially Met' },
        ],
      };
      return { teaching: [lesson] };
    });
    open('mode=manager&page=teaching&record=demo1');
    expect(await screen.findByText('3 of 4 (75%)')).toBeVisible();
    expect(screen.getByText('Timing unavailable')).toBeVisible();
    expect(screen.getByText('100 min')).toBeVisible();
    const list = within(screen.getByRole('dialog')).getByRole('list');
    const items = within(list).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent('Awaiting assessment');
    expect(within(items[1]).getAllByText('Partially Met')[0]).toBeVisible();
    fireEvent.click(screen.getByText('Participation and challenge'));
    expect(screen.getByText('Sustained challenge')).toBeVisible();
    expect(screen.getByText(/excludes the tutor/)).toBeVisible();
  });
  it('keeps the overview available when only Engagement fails, without counting zero calls', async () => {
    vi.mocked(readLearnerJson).mockImplementation(async (url) => {
      if (String(url).endsWith('/calls/')) throw new Error('Offline');
      return dataset;
    });
    open('mode=executive&page=overview');
    expect(await screen.findByText('Quality overview')).toBeVisible();
    expect(screen.getByText('Unavailable')).toBeVisible();
    expect(screen.queryByText('0 answered')).toBeNull();
  });
  it('opens linked calls from the matrix without skipping the session detail request', async () => {
    const session = { ...fixture, detailAvailable: true, callSummary: { count: 1, recorded: 1 } };
    const call = { id: '123', employee: 'Test agent', date: '2026-10-01', time: '14:04',
      duration: '2:02', answered: true, recordings: ['1:59'] };
    vi.mocked(readLearnerJson).mockImplementation(async (url) => {
      if (String(url).includes('/session/?')) return { sessionId: session.id, calls: [call] };
      if (String(url).endsWith('/calls/')) return { calls: [{ ...call, line: 'Line 01', rating: 'Good',
        recordings: [{ rating: 'Good' }] }] };
      if (String(url).endsWith('/actions/')) return { signed: [] };
      return { sessions: [session], start: dataset.start, unmatched: [] };
    });
    open('mode=team&page=iqa&links=recorded');
    fireEvent.click(await screen.findByText('Open calls (1)'));
    expect(await screen.findByText('Test agent')).toBeVisible();
    expect(screen.getByText('Recording 1', { exact: true })).toBeVisible();
    expect(screen.getByText('Duration: 1:59')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Play recording 1' })).toBeDisabled();
    const review = screen.getByRole('link', { name: 'Open call review' });
    expect(review).toHaveAttribute('href', '/?mode=team&page=calls&record=123');
    fireEvent.click(review);
    const recording = within(await screen.findByRole('article', { name: 'Recording 1' }));
    expect(recording.getByText('Good', { exact: true })).toBeVisible();
  });
  it('only shows checked sessions when filtering for no linked calls', async () => {
    const checked = { ...fixture, id: 'checked', learner: 'Checked learner', callSummary: { count: 0, recorded: 0 } };
    vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [fixture, checked] });
    open('mode=manager&page=reports&tab=session&links=none');
    expect(await screen.findByText('Checked learner')).toBeVisible();
    expect(screen.queryByText('Test Person')).toBeNull();
  });
  it('filters individual recording outcomes and opens the matched call', async () => {
    const call = { id: '123', employee: 'Test agent', date: '2026-10-01', time: '14:04', line: 'Line 01',
      duration: '2:02', answered: true, rating: 'Good, Bad', transcript: true,
      recordings: [{ rating: 'Good', score: null, transcript: 'processing' }, { rating: 'Bad', score: 0, duration: '1:59', transcript: 'ready' }] };
    vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, calls: [call] });
    open('mode=manager&page=reports&tab=calls&rating=Bad');
    fireEvent.click(await screen.findByRole('link', { name: 'Open call 123 by Test agent' }));
    const first = within(await screen.findByRole('article', { name: 'Recording 1' }));
    expect(first.getByText('Good', { exact: true })).toBeVisible();
    expect(first.getByText('Not scored')).toBeVisible();
    expect(first.getByText('processing')).toBeVisible();
    expect(first.getByText('Duration unavailable')).toBeVisible();
    const second = within(screen.getByRole('article', { name: 'Recording 2' }));
    expect(second.getByText('Bad', { exact: true })).toBeVisible();
    expect(second.getByText('0', { exact: true })).toBeVisible();
    expect(second.getByText('Ready', { exact: true })).toBeVisible();
    expect(second.getByText('Duration: 1:59')).toBeVisible();
    expect(second.getByRole('button', { name: 'Play recording 2' })).toBeDisabled();
    expect(screen.getByText('Audio playback and transcript text are not available in this view.')).toBeVisible();
    expect(screen.getByText(/1 rated bad/)).toBeVisible();
  });
  it('opens the manager checklist without analytics and filters on actual meeting evidence', async () => {
    const imported = { ...fixture, nativeLms: false };
    const native = { ...fixture, nativeLms: true, id: 'native', learner: 'Native example' };
    const pending = { ...native, endedLms: false, id: 'pending', learner: 'Waiting example' };
    vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [imported, native, pending] });
    open('mode=manager&page=reports&tab=session');
    expect(await screen.findByText('2 sessions')).toBeVisible();
    expect(screen.queryByText('Rating distribution')).toBeNull();
    expect(screen.queryByText('Criteria assessed')).toBeNull();
    expect(screen.queryByText('Waiting example')).toBeNull();
    fireEvent.change(screen.getByLabelText('Meeting scope'), { target: { value: 'native' } });
    expect(screen.getByText('Native example')).toBeVisible();
    expect(screen.queryByText('Test Person')).toBeNull();
    fireEvent.change(screen.getByLabelText('Meeting scope'), { target: { value: 'any' } });
    expect(screen.getByText('3 sessions')).toBeVisible();
  });
  it('keeps the charts on the manager analytics page', async () => {
    open('mode=manager&page=analytics&tab=ai');
    expect(await screen.findByText('Rating distribution')).toBeVisible();
    expect(screen.getByText('Monthly quality trend')).toBeVisible();
  });
  it('uses the UK cutoff and counts a session with both versions once', async () => {
    open('mode=manager&page=analytics');
    expect(await screen.findByText('1 session')).toBeInTheDocument();
    expect(screen.queryByText('Previous Learner')).toBeNull();
    fireEvent.change(screen.getByLabelText('Assessment criteria'), { target: { value: 'all' } });
    expect(screen.getByText('2 sessions')).toBeInTheDocument();
    expect(screen.getAllByText('Test Person')).toHaveLength(1);
    fireEvent.change(screen.getByLabelText('Assessment criteria'), { target: { value: 'old' } });
    expect(screen.getByText(/Legacy criterion/)).toBeInTheDocument();
    expect(screen.queryByText('Criteria assessed')).toBeNull();
  });
  it('clears a coach filter to find completed assessments directly', async () => {
    open('mode=executive&page=sessions&coach=Another');
    fireEvent.click(await screen.findByText('View all completed reports (1)'));
    expect(screen.getByLabelText('AI status')).toHaveValue('completed');
    expect(screen.getByText('Open PR report · 18 criteria')).toBeInTheDocument();
    expect(screen.queryByText('Previous Learner')).toBeNull();
  });
  it('shows only the selected checklist and keeps active filters', async () => {
    const mcm = {
      ...fixture,
      id: 'mcm',
      kind: 'MCM',
      learner: 'Second learner',
      answers: [],
      state: 'Awaiting checks',
    };
    vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [fixture, mcm] });
    open('mode=team&page=iqa&q=test');
    const tabs = within(await screen.findByRole('navigation', { name: 'Session list type' }));
    expect(tabs.queryByRole('link', { name: 'All' })).toBeNull();
    expect(tabs.getByRole('link', { name: 'PR' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getAllByRole('columnheader')).toHaveLength(20);
    expect(screen.queryByText('Satisfaction (Aptem)')).toBeNull();
    expect(screen.queryByText('Second learner')).toBeNull();
    fireEvent.click(tabs.getByRole('link', { name: 'MCM' }));
    expect(screen.getAllByRole('columnheader')).toHaveLength(17);
    expect(screen.getByText('Satisfaction (Aptem)')).toBeInTheDocument();
    expect(screen.getByText('Second learner')).toBeInTheDocument();
    expect(screen.queryByText('Test Person')).toBeNull();
    expect(screen.getByLabelText('Search session list')).toHaveValue('test');
  });
  it('paginates filtered rows and resets pagination on a new filter', async () => {
    const sessions = Array.from({ length: 21 }, (_, i) => ({
      ...fixture,
      id: 's' + i,
      learner: 'Learner ' + i,
    }));
    vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions });
    open('mode=team&page=iqa');
    const next = await screen.findByRole('button', { name: 'Next' });
    const previous = screen.getByRole('button', { name: 'Previous' });
    expect(previous).toBeDisabled();
    fireEvent.click(next);
    expect(next).toBeDisabled();
    expect(screen.getByText(/page 2 of 2/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search session list'), { target: { value: 'Learner 20' } });
    expect(previous).toBeDisabled();
    expect(screen.getByText(/page 1 of 1/)).toBeInTheDocument();
  });
  describe('session detail', () => {
    it.each(['manager&page=reports&tab=session', 'executive&page=sessions'])(
      'opens the same report for read-only inspection in Quality Team from %s', async source => {
        const session = { ...fixture, detailAvailable: true, detail: { sessionId: fixture.id } };
        vi.mocked(readLearnerJson).mockImplementation(async url => url.includes('/session-recording/') ?
          { sessionId: 'test', eventKey: 'event', parts: [{ recordingId: 'part', cues: {} }] } :
          { ...dataset, sessions: [session] });
        open('mode=' + source + '&criteria=old&record=test&detail=ai-report&coach=other');
        const original = within(await screen.findByRole('dialog'));
        expect(original.queryByLabelText('Full meeting recording')).toBeNull();
        const link = original.getByRole('link', { name: /Open in Quality Team/ });
        expect(link.getAttribute('href')).not.toMatch(/coach=|criteria=old/);
        fireEvent.click(link);
        const team = within(await screen.findByRole('dialog'));
        expect(await team.findByLabelText('Full meeting recording')).toBeVisible();
        expect(team.getByText('Quality Team · Read-only')).toBeVisible();
        expect(team.queryByText('View Old Criteria')).toBeNull();
        expect(team.queryByRole('link', { name: /Open in Quality Team/ })).toBeNull();
        expect(vi.mocked(readLearnerJson).mock.calls.some(([url]) => url.endsWith('/sessions/?scope=team'))).toBe(true);
        fireEvent.click(team.getByRole('link', { name: 'IQA Review' }));
        expect(team.getAllByRole('radio').every(input => input.matches(':disabled'))).toBe(true);
        expect(team.getAllByRole('textbox').every(input => input.hasAttribute('readonly'))).toBe(true);
        expect(team.queryByRole('button', { name: /save|sign off|submit/i })).toBeNull();
        fireEvent.click(team.getByRole('button', { name: 'Back to report' }));
        const returned = within(await screen.findByRole('dialog'));
        expect(returned.getByRole('link', { name: 'AI Report' })).toHaveAttribute('aria-current', 'page');
        expect(returned.getByRole('link', { name: /View details/ })).toBeVisible();
        expect(returned.queryByLabelText('Full meeting recording')).toBeNull();
      },
    );
    it('loads recording details only on request and returns to the filtered manager list on close', async () => {
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [
        { ...fixture, detailAvailable: true, detail: { sessionId: fixture.id } },
      ] });
      open('mode=manager&page=reports&tab=session&q=test&kind=PR');
      const link = await screen.findByRole('link', { name: /View details/ });
      expect(link.getAttribute('href')).not.toContain('q=test');
      expect(vi.mocked(readLearnerJson).mock.calls.some(([url]) => url.includes('recording') || url.includes('scope=team'))).toBe(false);
      fireEvent.click(link);
      const dialog = within(await screen.findByRole('dialog'));
      expect(dialog.getByText('Quality Team · Read-only')).toBeVisible();
      fireEvent.click(dialog.getByRole('button', { name: 'Close record' }));
      expect(await screen.findByLabelText('Search session list')).toHaveValue('test');
      expect(screen.getByRole('link', { name: /View details/ })).toBeVisible();
      expect(screen.queryByRole('dialog')).toBeNull();
    });
    it('keeps executive inspection focused on completed reports across filters, tabs and close', async () => {
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [
        fixture, { ...fixture, id: 'pending', learner: 'Pending review', answers: [] },
      ] });
      render(<MemoryRouter initialEntries={[{
        search: '?mode=team&page=iqa&kind=PR&status=completed&meetings=any',
        state: { reportOrigin: 'mode=executive&page=sessions&kind=PR&days=30' },
      }]}><RoutedHub /></MemoryRouter>);
      expect(await screen.findByRole('heading', { name: 'Session reports' })).toBeVisible();
      fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
      expect(screen.queryByText('Pending review')).toBeNull();
      fireEvent.click(screen.getByRole('link', { name: /Open PR report/ }));
      const dialog = within(await screen.findByRole('dialog'));
      fireEvent.click(dialog.getByRole('link', { name: 'Summary' }));
      fireEvent.click(dialog.getByRole('link', { name: 'View checklist' }));
      fireEvent.click(dialog.getByRole('button', { name: 'Back to reports' }));
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(screen.getByRole('link', { name: 'Back to Internal Quality' }))
        .toHaveAttribute('href', '/?mode=executive&page=sessions&kind=PR&days=30');
    });
    it('provides a way back to the executive dashboard if the details source fails', async () => {
      vi.mocked(readLearnerJson).mockRejectedValue(new Error('offline'));
      render(<MemoryRouter initialEntries={[{
        search: '?mode=team&page=iqa&kind=MCM',
        state: { reportOrigin: 'mode=executive&page=sessions&kind=MCM&days=30' },
      }]}><RoutedHub /></MemoryRouter>);
      expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load');
      expect(screen.getByRole('link', { name: 'Back to Internal Quality' }))
        .toHaveAttribute('href', '/?mode=executive&page=sessions&kind=MCM&days=30');
    });
    it('keeps an older meeting outside the team shortcut', async () => {
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [
        { ...fixture, date: '2026-12-13', detailAvailable: true, detail: { sessionId: fixture.id } },
      ] });
      open('mode=manager&page=reports&record=test&detail=ai-report');
      expect(within(await screen.findByRole('dialog')).queryByRole('link', { name: /Open in Quality Team/ })).toBeNull();
    });
    it('loads the selected LMS form independently of the saved rating', async () => {
      const support = { question: 'Example question about coach support', answer: 'Example selection' };
      const session = { ...fixture, kind: 'MCM', detailAvailable: true, answers: [
        { ...fixture.answers[0], id: 'mcm.satisfaction', score: 1, status: 'No', rag: 'red' },
      ] };
      vi.mocked(readLearnerJson).mockImplementation(async (url) =>
        url === '/coach_api/qms/hub/session/?id=test'
          ? { sessionId: 'test', learnerEmail: 'student@example.test', assigned: false,
              feedback: [support], satisfaction: [support], attendance: [
                { sessionRole: 'Learner', attended: false, seconds: 5, status: 'absent' },
              ] }
          : { ...dataset, sessions: [session] },
      );
      open('mode=executive&page=sessions&record=test');
      const dialog = within(await screen.findByRole('dialog'));
      expect(await dialog.findByText('student@example.test')).toBeVisible();
      expect(dialog.getByText('Not assigned')).toBeVisible();
      expect(dialog.getByText('Recorded absent')).toBeVisible();
      fireEvent.click(dialog.getByRole('link', { name: 'AI Report' }));
      expect(dialog.getByText('Example selection')).toBeVisible();
      expect(dialog.getByText(/1 \/ 5 · No/)).toBeVisible();
    });
    it('refreshes the saved rating and checklist together when returning to an open report', async () => {
      const form = { id: 'F1', sessionId: 'test', sourceReference: 'lms-review:curriculum:test:5',
        text: 'Example support question. Answer: Agree' };
      const answer = { ...fixture.answers[0], id: 'mcm.satisfaction', score: 1, status: 'No', rag: 'red' };
      const session = { ...fixture, kind: 'MCM', detailAvailable: true, answers: [answer] };
      const saved = { ...answer, score: 5, status: 'Yes', rag: 'green', evidence: [form] };
      let revised = false;
      vi.mocked(readLearnerJson).mockImplementation(async (url) =>
        url.includes('/hub/session/?') ? {
          sessionId: 'test', assessment: { state: 'Completed', version: rubrics.MCM.version,
            answers: [revised ? saved : answer] },
        } : { ...dataset, sessions: [session] },
      );
      open('mode=manager&page=reports&tab=session&kind=MCM&record=test&detail=ai-report&criterion=mcm.satisfaction');
      const dialog = within(await screen.findByRole('dialog'));
      expect(await dialog.findByText(/1 \/ 5 · No/)).toBeVisible();
      revised = true;
      fireEvent.focus(window);
      expect(await dialog.findByText(form.text)).not.toBeVisible();
      const satisfaction = within(dialog.getByRole('region', { name: 'Satisfaction (Aptem)' }));
      fireEvent.click(satisfaction.getByRole('button', { name: /Supporting evidence \(1\)/ }));
      expect(dialog.getByText(form.text)).toBeVisible();
      expect(dialog.getByText(/5 \/ 5 · Yes/)).toBeVisible();
      expect(dialog.queryByText(/1 \/ 5 · No/)).toBeNull();
      expect(screen.getByRole('link', { name: 'Satisfaction (Aptem) · Met' })).toBeInTheDocument();
    });
    it('identifies the saved LMS answer as written evidence without a transcript time', async () => {
      const form = { id: 'F1', sessionId: 'test', sourceReference: 'lms-review:curriculum:test:5',
        text: 'Example support question. Answer: Agree' };
      const session = { ...fixture, kind: 'MCM', answers: [
        { ...fixture.answers[0], id: 'mcm.satisfaction', status: 'Yes', evidence: [form] },
      ] };
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [session] });
      open('mode=executive&page=sessions&record=test');
      const dialog = within(await screen.findByRole('dialog'));
      fireEvent.click(dialog.getByRole('link', { name: 'AI Report' }));
      expect(dialog.getByText(form.text)).toBeVisible();
      expect(dialog.getByText(/Reviewed in this assessment/)).toBeVisible();
      expect(dialog.queryByText(/Time not recorded|does not include the linked form/)).toBeNull();
    });
    it('keeps the learner and manager distinct from Teams presenters', async () => {
      const detail = {
        sessionId: 'test',
        attendance: [
          { name: 'A', sessionRole: 'Learner', meetingRole: 'Presenter', seconds: 12, status: 'synced' },
          { name: 'B', sessionRole: 'Manager', meetingRole: 'Presenter', seconds: 0, status: 'synced' },
          { name: 'C', meetingRole: 'Presenter', status: 'synced' },
        ],
      };
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [{ ...fixture, detail }] });
      open('mode=executive&page=sessions&record=test');
      const dialog = within(await screen.findByRole('dialog'));
      expect(dialog.getAllByText('Yes · attended')).toHaveLength(1);
      fireEvent.click(dialog.getByRole('link', { name: 'Attendance' }));
      expect(dialog.getByRole('row', { name: /A Learner Presenter 0 min 12 sec/ })).toBeInTheDocument();
      expect(dialog.getByRole('row', { name: /B Manager Presenter 0 min 0 sec/ })).toBeInTheDocument();
      expect(dialog.getByRole('row', { name: /C Unverified Presenter/ })).toBeInTheDocument();
    });
    it.each([['manager', 'PR'], ['manager', 'MCM'], ['team', 'PR'], ['team', 'MCM']])('shows %s %s attendance with check and cross icons without treating pending or unknown records as absent', async (mode, kind) => {
      const detail = { sessionId: 'test', attendance: [
        { name: 'Example coach', sessionRole: 'Coach', meetingRole: 'Organizer', attended: true, seconds: 2164, status: 'attended' },
        { name: 'Example learner', sessionRole: 'Learner', meetingRole: 'Presenter', attended: false, seconds: 5, status: 'absent' },
        { name: 'Example manager', sessionRole: 'Manager', attended: false, seconds: 0, status: 'pending' },
        { name: 'Example guest', meetingRole: 'Presenter', seconds: 0, status: 'synced' },
      ] };
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [{ ...fixture, kind, detail }] });
      open(`mode=${mode}&page=${mode === 'team' ? 'iqa' : 'reports'}&tab=session&record=test&detail=attendance`);
      const dialog = within(await screen.findByRole('dialog'));
      const table = within(dialog.getByRole('table', { name: 'Recorded meeting attendance' }));
      const present = table.getByRole('row', { name: /Example coach/ });
      expect(within(present).getByText('Attended', { exact: true })).toBeVisible();
      expect(present.querySelector('svg.lucide-check')).toHaveAttribute('aria-hidden', 'true');
      expect(within(present).getByText('36 min 4 sec')).toBeVisible();
      const absent = table.getByRole('row', { name: /Example learner/ });
      expect(within(absent).getByText('Absent', { exact: true })).toBeVisible();
      expect(absent.querySelector('svg.lucide-x')).toHaveAttribute('aria-hidden', 'true');
      expect(within(absent).getByText('0 min 5 sec')).toBeVisible();
      expect(within(table.getByRole('row', { name: /Example manager/ })).getByText('Awaiting report')).toBeVisible();
      const unknown = within(table.getByRole('row', { name: /Example guest/ }));
      expect(unknown.getByText('Unconfirmed')).toBeVisible();
      expect(unknown.getByText('Source: synced')).toBeVisible();
      expect(unknown.getByText('Unverified')).toBeVisible();
      expect(table.getAllByText('Absent', { exact: true })).toHaveLength(1);
      expect(dialog.queryByRole('checkbox')).toBeNull();
    });
    it.each([{ attendance: [], state: 'empty' }, { attendance: undefined, state: 'unavailable' }])('keeps $state attendance separate from absence', async ({ attendance }) => {
      const detail = { sessionId: 'test', attendance, manager: 'Example manager' };
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [{ ...fixture, detail }] });
      open('mode=manager&page=reports&tab=session&record=test&detail=attendance');
      const dialog = within(await screen.findByRole('dialog'));
      expect(dialog.getByText(attendance ? 'No attendance records for this session.' : 'Participant records are not available in this view yet.')).toBeVisible();
      expect(dialog.getByText('These roles do not confirm attendance.')).toBeVisible();
      expect(dialog.queryByText('Absent', { exact: true })).toBeNull();
      expect(dialog.queryByText('Attended', { exact: true })).toBeNull();
    });
    it('does not present contacts or other sessions as attendance and linked calls', async () => {
      const detail = { sessionId: 'different', manager: 'Unrelated', calls: [{ employee: 'Unrelated' }] };
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [{ ...fixture, detail }] });
      open('mode=manager&page=reports&tab=session&record=test&detail=attendance');
      const dialog = within(await screen.findByRole('dialog'));
      expect(dialog.getByText('Session contacts')).toBeInTheDocument();
      expect(dialog.queryByText('Yes · attended')).toBeNull();
      expect(dialog.queryByText('Unrelated')).toBeNull();
      fireEvent.click(dialog.getByRole('link', { name: 'Calls' }));
      expect(dialog.getByText(/Linked call details are not available/)).toBeInTheDocument();
      expect(dialog.queryByText('Unrelated')).toBeNull();
    });
    it.each(['PR', 'MCM'] as const)('presents manager %s ratings, missing assessments and criterion navigation without extra reads', async kind => {
      const criteria = rubrics[kind].criteria;
      const evidence = [
        { id: 'actual', sessionId: 'test', sourceReference: 'attendance:test', text: '2026-07-09T09:00:00Z to 2026-07-09T10:00:00Z' },
        { id: 'foreign', sessionId: 'another-session', sourceReference: 'transcript:other', text: 'Unrelated evidence' },
      ];
      const answers = ['green', 'amber', 'red'].map((rag, i) => ({ ...fixture.answers[i], id: criteria[i].id, rag,
        score: [5, 3, 1][i], status: ['Met', 'Partially met', 'Not met'][i], evidence: i === 0 ? evidence : [] }));
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [{ ...fixture, kind, answers }] });
      open(`mode=manager&page=reports&tab=session&kind=${kind}&record=test&detail=ai-report&criterion=${criteria[0].id}`);
      const dialog = within(await screen.findByRole('dialog'));
      const overview = await dialog.findByRole('region', { name: 'Report rating summary' });
      expect(overview).toHaveTextContent(`${criteria.length - 3} not assessed`);
      expect(within(overview).getAllByText('1', { selector: 'strong' })).toHaveLength(3);
      const evidenceCard = within(dialog.getByRole('region', { name: criteria[0].label }));
      const evidenceToggle = evidenceCard.getByRole('button', { name: /Supporting evidence \(1\)/ });
      expect(evidenceToggle).toHaveAttribute('aria-expanded', 'false');
      fireEvent.click(evidenceToggle);
      expect(dialog.getByText('9 Jul 2026, 10:00:00 – 11:00:00')).toBeVisible();
      expect(dialog.queryByText('Unrelated evidence')).toBeNull();
      expect(dialog.getAllByText('No saved AI assessment is available for this criterion.')).toHaveLength(criteria.length - 3);
      const emptyEvidence = within(dialog.getByRole('region', { name: criteria[1].label }));
      expect(emptyEvidence.getByText('No supporting evidence is attached to this saved rating.')).not.toBeVisible();
      fireEvent.click(emptyEvidence.getByRole('button', { name: /Supporting evidence \(0\)/ }));
      expect(emptyEvidence.getByText('No supporting evidence is attached to this saved rating.')).toBeVisible();
      const reads = vi.mocked(readLearnerJson).mock.calls.length;
      const nav = dialog.getByRole('navigation', { name: 'Report criteria' });
      fireEvent.click(within(nav).getByRole('link', { name: new RegExp(criteria[1].label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) }));
      expect(within(nav).getAllByRole('link')[1]).toHaveAttribute('aria-current', 'location');
      expect(vi.mocked(readLearnerJson).mock.calls).toHaveLength(reads);
      fireEvent.click(dialog.getByText('View Old Criteria'));
      expect(dialog.getByText('Legacy criterion')).toBeVisible();
      expect(dialog.queryByRole('region', { name: 'Report rating summary' })).toBeNull();
      fireEvent.click(dialog.getByText('View New Criteria'));
      expect(dialog.getByRole('region', { name: 'Report rating summary' })).toBeVisible();
    });
    it.each([['green', 5, 'Yes'], ['red', 1, 'No']])('keeps %s findings visible while supporting evidence starts collapsed and opens as one list', async (rag, score, status) => {
      const criterion = rubrics.MCM.criteria[2];
      const answer = { ...fixture.answers[0], id: criterion.id, rag, score, status,
        explanation: 'The learner described a workplace example. Independent reflection was not fully evidenced.',
        limitations: ['No supporting document was supplied.'], evidence: [
          { id: 'one', sessionId: 'test', sourceReference: 'transcript:test', speaker: 'Example learner', timestamp: '00:04:20', text: 'An unchanged first quote.' },
          { id: 'two', sessionId: 'test', sourceReference: 'transcript:test', speaker: 'Example coach', timestamp: '00:05:30', text: 'An unchanged second quote.' },
          { id: 'foreign', sessionId: 'another', sourceReference: 'transcript:another', timestamp: '00:06:30', text: 'Unrelated quote.' },
        ] };
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [{ ...fixture, kind: 'MCM', answers: [answer] }] });
      open(`mode=manager&page=reports&kind=MCM&record=test&detail=ai-report&criterion=${criterion.id}`);
      const dialog = within(await screen.findByRole('dialog'));
      const card = within(await dialog.findByRole('region', { name: criterion.label }));
      expect(card.getByText(`${score} / 5 · ${status}`)).toBeVisible();
      const findings = within(card.getByRole('region', { name: 'Assessment findings' }));
      expect(findings.getAllByRole('listitem').map(item => item.textContent)).toEqual([
        'The learner described a workplace example.', 'Independent reflection was not fully evidenced.',
      ]);
      expect(card.getByText('No supporting document was supplied.')).toBeVisible();
      const toggle = card.getByRole('button', { name: /Supporting evidence \(2\)/ });
      expect(toggle).toHaveAttribute('aria-expanded', 'false');
      expect(card.getByText('An unchanged first quote.')).not.toBeVisible();
      expect(card.getByText('An unchanged second quote.')).not.toBeVisible();
      const reads = vi.mocked(readLearnerJson).mock.calls.length;
      fireEvent.click(toggle);
      expect(toggle).toHaveAttribute('aria-expanded', 'true');
      expect(card.getByText('An unchanged first quote.')).toBeVisible();
      expect(card.getByText('An unchanged second quote.')).toBeVisible();
      expect(card.queryByText('Unrelated quote.')).toBeNull();
      expect(card.queryByRole('button', { name: /View quote|Hide quote/ })).toBeNull();
      expect(card.getByText('Example learner · At 00:04:20')).toBeVisible();
      expect(card.getByText('Example coach · At 00:05:30')).toBeVisible();
      expect(card.getByText(`${score} / 5 · ${status}`)).toBeVisible();
      fireEvent.click(toggle);
      expect(toggle).toHaveAttribute('aria-expanded', 'false');
      expect(card.getByText('An unchanged first quote.')).not.toBeVisible();
      expect(card.getByText('An unchanged second quote.')).not.toBeVisible();
      expect(findings.getAllByRole('listitem')).toHaveLength(2);
      expect(readLearnerJson).toHaveBeenCalledTimes(reads);
    });
    it('keeps original and new ratings separate and filters cited passages', async () => {
      const evidence = [
        { id: 'c1', sessionId: 'test', speaker: 'Coach', text: 'Example passage', timestamp: '00:00:10' },
      ];
      const answers = fixture.answers.map((a) => ({ ...a, evidence }));
      vi.mocked(readLearnerJson).mockResolvedValue({ ...dataset, sessions: [{ ...fixture, answers }] });
      open('mode=manager&page=reports&record=test&detail=ai-report');
      const dialog = within(await screen.findByRole('dialog'));
      expect(dialog.getAllByText('Reviewed cue')).toHaveLength(18);
      fireEvent.click(dialog.getByText('View Old Criteria'));
      expect(dialog.getByText('Legacy criterion')).toBeInTheDocument();
      expect(dialog.queryByText('Reviewed cue')).toBeNull();
      fireEvent.click(dialog.getByRole('link', { name: 'Transcript' }));
      expect(dialog.getAllByText('Example passage')).toHaveLength(1);
      fireEvent.change(dialog.getByLabelText('Search transcript'), { target: { value: 'absent' } });
      expect(dialog.getByText('No matching passages.')).toBeInTheDocument();
    });
  });
  it('keeps provider failures visible without synthetic results', async () => {
    vi.mocked(readLearnerJson).mockRejectedValue(new Error('Unavailable'));
    open('mode=manager&page=analytics');
    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load');
    expect(screen.queryByText('Sample Learner 01')).toBeNull();
  });
  it.each([
    ['mode=team&page=calls', 'Engagement employees'],
    ['mode=team&page=teaching', 'Live Session Analysis'],
    ['mode=team&page=feedback', 'Feedback responses'],
    ['mode=team&page=feedback&tab=findings', 'Internal findings'],
    ['page=teaching', 'Live Session Analysis'],
    ['mode=executive&page=overview', 'Quality overview'],
    ['page=feedback', 'Feedback responses'],
    ['mode=executive&page=feedback', 'Respondent feedback'],
    ['mode=executive&page=coverage', 'IQA coverage'],
    ['page=analytics&tab=human', 'Historical human IQA'],
    ['mode=executive&page=calls', 'Call quality'],
    ['page=tickets', 'Tickets'],
  ])('renders %s using only the API', async (query, heading) => {
    open(query);
    expect((await screen.findAllByRole('heading', { name: heading })).length).toBeGreaterThan(0);
    expect(screen.queryByText(/UI preview/)).toBeNull();
  });
});
