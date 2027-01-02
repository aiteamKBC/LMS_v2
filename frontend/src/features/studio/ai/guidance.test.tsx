import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { StudioAI } from './StudioAI';
import { GuidanceScreenRegistration, StudioGuidanceProvider } from './GuidanceProvider';
import type { GuidanceScreen } from './guidance';
import { guidanceTarget, workflowIntent, useScreenGuidance } from './guidance';
import { AssignmentGuidance } from './AssignmentGuidance';

const mocks = vi.hoisted(() => ({ ask: vi.fn(), write: vi.fn() }));
vi.mock('../lovable/context', () => ({ useReferenceStudio: () => ({ identity: { kind: 'commercial', id: '42' }, weekly: { real: null }, points: { data: null }, scrollPositions: { current: {} } }) }));
vi.mock('./api', async original => ({ ...await original<typeof import('./api')>(), askStudioAI: mocks.ask }));
beforeEach(() => { mocks.ask.mockClear(); mocks.write.mockClear(); Element.prototype.scrollIntoView = vi.fn(); });
afterEach(cleanup);

function Harness() {
  const location = useLocation(), navigate = useNavigate();
  const nextPage = location.pathname.endsWith('/answer');
  return <>
    <GuidanceScreenRegistration workflow="assignment" page="Monthly Assignment" step={nextPage ? 'Assignment answer' : 'Instructions'} state="available"
      next={nextPage ? 'answer' : 'open-assignment'} actions={nextPage
        ? [{ target: 'answer', label: 'Your answer', required: true, instruction: 'Write your own answer.' }]
        : [{ target: 'open-assignment', label: 'Next', instruction: 'Read the instructions, then select Next.' }]} />
    {nextPage ? <textarea data-studio-guide="answer" aria-label="Your answer" onChange={mocks.write} />
      : <button data-studio-guide="open-assignment" onClick={() => navigate('/studio/assignments/answer')}>Next</button>}
    <StudioAI />
  </>;
}
const open = () => fireEvent.click(screen.getByRole('button', { name: 'Ask Studio AI' }));
function ask(text: string) {
  fireEvent.change(screen.getByRole('textbox', { name: 'Message Studio AI' }), { target: { value: text } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
}
it('guides live screens, waits for learner interaction and retains guidance across navigation and close/reopen without AI calls', async () => {
  render(<MemoryRouter initialEntries={['/studio/assignments']}><StudioGuidanceProvider><Harness /></StudioGuidanceProvider></MemoryRouter>);
  open(); ask('How do I submit my assignment?');
  fireEvent.click(await screen.findByRole('button', { name: 'Show Me: Next' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Next' })).toHaveClass('studio-ai-target'));
  expect(screen.queryByRole('textbox', { name: 'Your answer' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  await screen.findByText('Write your own answer.');
  expect(mocks.write).not.toHaveBeenCalled();
  open();
  expect(screen.getByRole('region', { name: 'Current screen guidance' })).toHaveTextContent('Assignment answer');
  fireEvent.click(screen.getByRole('button', { name: 'Close Studio AI' })); open();
  fireEvent.click(screen.getByRole('button', { name: 'Show Me: Your answer' }));
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Your answer' })).toHaveFocus());
  expect(screen.getByRole('textbox', { name: 'Your answer' })).toHaveValue('');
  expect(mocks.ask).not.toHaveBeenCalled(); expect(mocks.write).not.toHaveBeenCalled();
});

function Snapshot() {
  const guide = useScreenGuidance();
  return <><output data-testid="next">{guide.next?.target ?? 'none'}</output><output data-testid="workflow">{guide.context?.workflow ?? 'none'}</output><output data-testid="screen">{JSON.stringify(guide.context?.screens)}</output><button onClick={() => guide.request('How do I submit my assignment?')}>Guide</button></>;
}
it('projects canonical missing checks without copying labels, answers, private query strings or assessment content', async () => {
  render(<MemoryRouter initialEntries={['/studio/assignments?notes=SECRET']}><StudioGuidanceProvider>
    <AssignmentGuidance step={0} locked={false} historical={false} failed={false} saving={false} pending={false} missing={['answer']}
      checkError={false} checks={[{ key: 'answer', passed: false }]} ready={false} canSubmit={false} preview={false} />
    <Snapshot /><textarea aria-label="Private answer" defaultValue="PRIVATE ANSWER" />
  </StudioGuidanceProvider></MemoryRouter>);
  const output = await screen.findByTestId('screen');
  expect(output).toHaveTextContent('assignment-answer'); expect(output).not.toHaveTextContent('PRIVATE ANSWER'); expect(output).not.toHaveTextContent('SECRET');
  // Internal route matching never appears in the user-visible description or network payload.
  expect(mocks.ask).not.toHaveBeenCalled();
});

it('cleans registrations on unmount and prevents stale, hidden, disabled and selector-injection targets', () => {
  const result = render(<><button data-studio-guide="target" disabled>Disabled</button><div hidden><button data-studio-guide="target">Hidden</button></div></>);
  expect(guidanceTarget('target')).toBeNull(); expect(guidanceTarget('target"],input')).toBeNull();
  result.rerender(<button data-studio-guide="target">Available</button>);
  expect(guidanceTarget('target')).toBe(screen.getByRole('button'));
  result.unmount(); expect(guidanceTarget('target')).toBeNull();
});

it.each([
  { state: 'complete' as const }, { next: 'second' }, { step: 'Next step' },
])('clears the spotlight when the current step changes: %j', async change => {
  const ui = (props: Partial<GuidanceScreen> = {}) => <MemoryRouter initialEntries={['/studio/assignments']}><StudioGuidanceProvider>
    <GuidanceScreenRegistration workflow="assignment" page="Monthly Assignment" step="Instructions" state="available" next="first"
      actions={[{ target: 'first', label: 'First', instruction: 'Read instructions.' }, { target: 'second', label: 'Second', instruction: 'Continue.' }]} {...props} />
    <button data-studio-guide="first">First target</button><button data-studio-guide="second">Second target</button><StudioAI />
  </StudioGuidanceProvider></MemoryRouter>;
  const view = render(ui()); open(); ask('How do I submit my assignment?');
  fireEvent.click(await screen.findByRole('button', { name: 'Show Me: First' }));
  expect(screen.getByRole('button', { name: 'First target' })).toHaveClass('studio-ai-target');
  view.rerender(ui({ state: 'loading', next: undefined }));
  expect(screen.getByRole('button', { name: 'First target' })).toHaveClass('studio-ai-target');
  view.rerender(ui());
  expect(screen.getByRole('button', { name: 'First target' })).toHaveClass('studio-ai-target');
  view.rerender(ui(change));
  await waitFor(() => expect(document.querySelector('.studio-ai-spotlight')).toBeNull());
  expect(screen.getByRole('button', { name: 'First target' })).not.toHaveClass('studio-ai-target');
  expect(mocks.ask).not.toHaveBeenCalled();
});

it('removes the active spotlight when guidance ends', async () => {
  render(<MemoryRouter initialEntries={['/studio/assignments']}><StudioGuidanceProvider><Harness /></StudioGuidanceProvider></MemoryRouter>);
  open(); ask('How do I submit my assignment?');
  fireEvent.click(await screen.findByRole('button', { name: 'Show Me: Next' }));
  expect(document.querySelector('.studio-ai-spotlight')).not.toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'End guidance' }));
  await waitFor(() => expect(document.querySelector('.studio-ai-spotlight')).toBeNull());
  expect(mocks.ask).not.toHaveBeenCalled(); expect(mocks.write).not.toHaveBeenCalled();
});

it('does not activate a workflow for requests for protected answers', () => {
  expect(workflowIntent('Give me the quiz answers', null)).toBeNull();
  expect(workflowIntent('How do I submit my assignment?', null)).toBe('assignment');
  expect(workflowIntent('continue', 'assignment')).toBe('assignment');
});

it('resets the guide when its authorized identity scope is replaced', async () => {
  const ui = (key: string) => <MemoryRouter><StudioGuidanceProvider key={key}><Snapshot /></StudioGuidanceProvider></MemoryRouter>;
  const view = render(ui('learner-a'));
  fireEvent.click(screen.getByRole('button', { name: 'Guide' }));
  expect(screen.getByTestId('workflow')).toHaveTextContent('assignment');
  await act(async () => view.rerender(ui('learner-b')));
  expect(screen.getByTestId('workflow')).toHaveTextContent('none');
  expect(mocks.ask).not.toHaveBeenCalled();
});

it('follows the existing booking dialog within assignment guidance and restores the wizard on close', async () => {
  const ui = (dialog: boolean) => <MemoryRouter initialEntries={['/studio/assignments']}><StudioGuidanceProvider>
    <GuidanceScreenRegistration workflow="assignment" page="Monthly Assignment" step="Coaching" state="available" next="assignment-meeting" actions={[{target:'assignment-meeting',label:'Coaching',instruction:'Choose your coaching meeting.'}]} />
    {dialog && <GuidanceScreenRegistration workflow="book-mcm" page="Coaching & Reviews" dialog="Booking" priority={100} step="Choose time" state="available" next="booking-time" leave="booking-close" actions={[{target:'booking-time',label:'Time',instruction:'Choose an offered time.'},{target:'booking-close',label:'Close',instruction:'Close booking.'}]} />}
    <Snapshot />
  </StudioGuidanceProvider></MemoryRouter>;
  const view = render(ui(false)); fireEvent.click(screen.getByRole('button',{name:'Guide'}));
  expect(screen.getByTestId('next')).toHaveTextContent('assignment-meeting');
  view.rerender(ui(true)); await waitFor(()=>expect(screen.getByTestId('next')).toHaveTextContent('booking-time'));
  view.rerender(ui(false)); await waitFor(()=>expect(screen.getByTestId('next')).toHaveTextContent('assignment-meeting'));
});

it.each([
  {failed:true, target:'assignment-reload'},
  {locked:true, target:'assignment-preview'},
  {preview:true, target:'assignment-preview-close'},
  {saveError:true, target:'assignment-save'},
  {pending:true, target:'none'},
  {checkError:true, target:'assignment-retry-check'},
  {step:7,checks:[{key:'hours',passed:false}],target:'assignment-fix-hours'},
  {step:7,canSubmit:true,target:'assignment-submit'},
])('uses the current canonical assignment state for $target', async input => {
  const {target,...state}=input;
  render(<MemoryRouter initialEntries={['/studio/assignments']}><StudioGuidanceProvider>
    <AssignmentGuidance step={0} locked={false} historical={false} failed={false} saving={false} pending={false} missing={[]}
      checkError={false} checks={[]} ready={true} canSubmit={false} preview={false} {...state} /><Snapshot />
  </StudioGuidanceProvider></MemoryRouter>);
  fireEvent.click(screen.getByRole('button',{name:'Guide'}));
  await waitFor(()=>expect(screen.getByTestId('next')).toHaveTextContent(target));
  expect(mocks.ask).not.toHaveBeenCalled(); expect(mocks.write).not.toHaveBeenCalled();
});

it('leaves ordinary Tab View unregistered and factual count questions with the existing intelligence path', () => {
  render(<MemoryRouter initialEntries={['/learner/monthly-logs']}><StudioGuidanceProvider>
    <GuidanceScreenRegistration workflow="monthly-logs" page="Monthly Logs" step="Choose month" state="available" actions={[]} /><Snapshot />
  </StudioGuidanceProvider></MemoryRouter>);
  expect(screen.getByTestId('screen')).toHaveTextContent('[]');
  expect(workflowIntent('How many assignments have I completed?',null)).toBeNull();
});
