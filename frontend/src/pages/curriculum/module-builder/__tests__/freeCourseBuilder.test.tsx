import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import * as api from '@/lib/curriculumApi';
import { showCurriculumConfirm } from '@/components/feature/CurriculumSweetAlert';
import { coachFetch } from '@/lib/coachFetch';
import FreeCourseBuilder from '../FreeCourseBuilder';
import { freeCourseReturnTo, freeCourseSaveInput, newFreeCourseWeek } from '../freeCourseBuilderData';
HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
vi.mock('../../quiz-xml/edit/QuizEditorPanel', () => ({ QuizEditorPanel: ({ quizId }: { quizId: number }) => <p>Editing quiz {quizId}</p> }));

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock('@/components/feature/CurriculumSweetAlert', () => ({ showCurriculumConfirm: vi.fn(), showCurriculumAlert: vi.fn() }));
vi.mock('@/lib/coachFetch', () => ({ coachFetch: vi.fn() }));
vi.mock('../RichTextEditor', () => ({ RichTextDraft: ({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) => <label>{label}<textarea value={value} onChange={event => onChange(event.target.value)} /></label> }));
vi.mock('@/lib/curriculumApi', async original => ({
  ...(await original<typeof import('@/lib/curriculumApi')>()),
  fetchFreeCourseAuthoringCourse: vi.fn(), updateFreeCourseAuthoring: vi.fn(),
  createFreeCourseAuthoring: vi.fn(), fetchFreeCourseAuthoringCatalogue: vi.fn(),
  createFreeCourseQuiz: vi.fn(), unlinkFreeCourseQuiz: vi.fn(),
}));
vi.mock('../../week-builder/weekTemplateData', async original => ({
  ...(await original<typeof import('../../week-builder/weekTemplateData')>()),
  fetchComponentPointsDefaults: vi.fn(async () => ({ reading: 5 })),
}));

function course(): api.FreeCourseAuthoringDocument {
  return {
    schemaVersion: 'free-course-authoring.v1', scope: 'course', revision: 'fcv1:first',
    course: { courseId: 'FREE-1', courseName: 'Independent course', description: 'Keep course description', coverImageUrl: '/cover.png', displayOrder: 4, courseType: 'free', isForSale: false, price: null, currency: 'GBP' },
    weeks: [{ freeCourseWeekId: 'W-1', legacyCopiedFromWeekId: 'TEMPLATE-7', weekNumber: 1, title: 'First week', summary: 'Keep summary', learningOutcomes: { outcome: 'Keep original shape' }, status: 'active', holidayNoteEnabled: true, holidayNote: 'Keep holiday', displayOrder: 0,
      components: [{ id: 'C-1', freeCourseWeekId: 'W-1', type: 'reading', title: 'Read introduction', description: 'Keep description', expectedOtjh: 0, points: 5, reflectionRequired: false, workplaceEvidenceRequired: false, tutorValidationRequired: false, displayOrder: 0, settings: { readingContent: '<p>Original reading</p>', readingSource: 'Written in LMS', resourceUrl: '/original.pdf', customSetting: { keep: true } } }],
    }], integrity: { status: 'ok', issues: [], legacyQuizReferenceCount: 0 },
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.createFreeCourseAuthoring).mockReset();
  vi.mocked(api.fetchFreeCourseAuthoringCatalogue).mockResolvedValue({ schemaVersion: 'free-course-authoring.v1', scope: 'catalogue', revision: 'catalogue-1', courses: [] });
  vi.mocked(api.fetchFreeCourseAuthoringCourse).mockResolvedValue(course());
  vi.mocked(api.updateFreeCourseAuthoring).mockResolvedValue(course());
  vi.mocked(coachFetch).mockImplementation(async () => new Response(JSON.stringify({ enabled: true, saved: false, import: null })));
  // Every authoring call in these tests must use a mock; never contact an LMS.
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected network request'); }));
});
afterEach(() => vi.unstubAllGlobals());
function open() { return render(<MemoryRouter initialEntries={['/curriculum/module-builder?freeCourse=FREE-1']}><FreeCourseBuilder courseId="FREE-1" /></MemoryRouter>); }

async function openNewVideo() {
  render(<MemoryRouter initialEntries={[{ pathname: '/curriculum/module-builder', search: '?freeCourse=new',
    state: { freeCourseDraft: { courseName: 'New independent course', weeks: 1 } } }]}><FreeCourseBuilder courseId="new" /></MemoryRouter>);
  // The shared authoring controls are lazy-loaded on the first editor visit.
  await userEvent.click(await screen.findByRole('button', { name: /Add the first component/i }, { timeout: 10000 }));
  await userEvent.click(screen.getByRole('button', { name: /^Video/i }));
  return screen.findByLabelText('Upload MP4 to LMS and Bunny');
}

it('keeps a new course video local until the course has a saved identity', async () => {
  vi.mocked(coachFetch).mockImplementation(async () => new Response(JSON.stringify({ error: 'This Free Course is no longer available.' }), { status: 400 }));
  const picker = await openNewVideo();
  fireEvent.change(picker, { target: { files: [new File(['video'], 'new-course.mp4', { type: 'video/mp4' })] } });
  expect(screen.getByText(/new-course.mp4.*Selected/)).toBeVisible();
  expect(coachFetch).not.toHaveBeenCalled();
  expect(api.fetchFreeCourseAuthoringCourse).not.toHaveBeenCalled();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it.each(['new', 'saved'])('preserves a %s course draft and selected MP4 when its writer is disabled', async kind => {
  const disabled = new api.CurriculumApiError('The canonical Free Course writer is disabled.', 503,
    '/curriculum/free-courses/authoring/', { code: 'free_course_writer_disabled' });
  vi.mocked(api.createFreeCourseAuthoring).mockRejectedValue(disabled);
  vi.mocked(api.updateFreeCourseAuthoring).mockRejectedValue(disabled);
  let picker: HTMLElement;
  if (kind === 'new') picker = await openNewVideo();
  else {
    const original = course();
    original.weeks[0].components[0] = { ...original.weeks[0].components[0], type: 'video', title: 'Existing video' };
    vi.mocked(api.fetchFreeCourseAuthoringCourse).mockResolvedValue(original);
    open();
    await userEvent.click(await screen.findByText('Existing video'));
    picker = await screen.findByLabelText('Upload MP4 to LMS and Bunny');
  }
  fireEvent.change(screen.getByLabelText('Course name'), { target: { value: 'Keep this draft' } });
  fireEvent.change(picker, { target: { files: [new File(['video'], 'keep-this.mp4', { type: 'video/mp4' })] } });
  await userEvent.click(screen.getByRole('button', { name: /^(Create free course|Save free course)$/ }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Free course saving is temporarily unavailable. Your draft and selected files have been kept.');
  expect(screen.getByLabelText('Course name')).toHaveValue('Keep this draft');
  expect(screen.getByText(/keep-this.mp4.*Selected/)).toBeVisible();
  expect(vi.mocked(coachFetch).mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false);
  expect(screen.queryByText('Free course saved')).not.toBeInTheDocument();
});

it('retries a new course MP4 on its saved identity without creating another course', async () => {
  let saved = course();
  vi.mocked(api.createFreeCourseAuthoring).mockImplementation(async input => {
    const video = (input as ReturnType<typeof freeCourseSaveInput>).weeks[0].components[0];
    saved = course();
    saved.revision = 'fcv1:created';
    saved.weeks[0].components = [{ ...video, id: 'C-VIDEO', freeCourseWeekId: 'W-1' }];
    saved.clientIdMap = { components: { [video.clientId!]: 'C-VIDEO' } };
    return saved;
  });
  vi.mocked(api.updateFreeCourseAuthoring).mockImplementation(async () => ({ ...saved, revision: 'fcv1:retry' }));
  let uploads = 0;
  vi.mocked(coachFetch).mockImplementation(async (url, options) => {
    if (options?.method !== 'POST') return new Response(JSON.stringify({ enabled: true, saved: true, import: null }));
    expect(String(url)).toContain('/videos/free_course/FREE-1/C-VIDEO/');
    uploads += 1;
    if (uploads === 1) return new Response(JSON.stringify({ error: 'Storage unavailable' }), { status: 503 });
    expect((options.body as FormData).get('expectedRevision')).toBe('fcv1:retry');
    const document = structuredClone(saved);
    document.revision = 'fcv1:file';
    document.weeks[0].components[0].settings = { videoUrl: '/synthetic.mp4', sourceType: 'HTML (MP4)' };
    return new Response(JSON.stringify({ savedSettings: document.weeks[0].components[0].settings, course: document, import: { status: 'queued' } }), { status: 202 });
  });
  const picker = await openNewVideo();
  fireEvent.change(picker, { target: { files: [new File(['video'], 'retry-new.mp4', { type: 'video/mp4' })] } });
  await userEvent.click(screen.getByRole('button', { name: 'Create free course' }));
  await waitFor(() => expect(screen.getAllByRole('alert').some(item => item.textContent?.includes('MP4 upload did not finish'))).toBe(true));
  expect(screen.getByText(/retry-new.mp4.*Selected/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: /^(Create free course|Save free course)$/ }));
  expect(await screen.findByText('Free course saved')).toBeVisible();
  expect(api.createFreeCourseAuthoring).toHaveBeenCalledTimes(1);
  expect(api.updateFreeCourseAuthoring).toHaveBeenCalledWith('FREE-1', expect.objectContaining({ expectedRevision: 'fcv1:created' }));
  expect(uploads).toBe(2);
  expect(screen.queryByText(/retry-new.mp4.*Selected/)).not.toBeInTheDocument();
});

describe('Free Course in Module Builder', () => {
  it('links an existing quiz ID to the saved Free Course component', async () => {
    const document = course();
    document.weeks[0].components[0] = { ...document.weeks[0].components[0], type: 'quiz', title: 'Knowledge check', settings: {} };
    vi.mocked(api.fetchFreeCourseAuthoringCourse).mockResolvedValue(document);
    const linked = structuredClone(document);
    linked.revision = 'fcv1:linked';
    linked.weeks[0].components[0].settings = { linkedQuizId: 42 };
    vi.mocked(api.createFreeCourseQuiz).mockResolvedValue({ quiz: { quiz: { id: 42 }, questions: [] }, course: linked } as Awaited<ReturnType<typeof api.createFreeCourseQuiz>>);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ results: [{ id: 42, title: 'Shared quiz' }] }) }));
    open();
    await userEvent.click(await screen.findByText('Knowledge check', {}, { timeout: 5000 }));
    await userEvent.click(await screen.findByRole('button', { name: 'Link existing quiz' }));
    await screen.findByRole('option', { name: 'Shared quiz' });
    fireEvent.change(screen.getByRole('combobox', { name: 'Quiz' }), { target: { value: '42' } });
    await userEvent.click(screen.getByRole('button', { name: 'Link quiz' }));
    expect(await screen.findByText('Editing quiz 42')).toBeInTheDocument();
    expect(api.createFreeCourseQuiz).toHaveBeenCalledWith('FREE-1', expect.objectContaining({ quizId: 42, componentId: 'C-1', freeCourseWeekId: 'W-1', expectedRevision: 'fcv1:first' }));
  });
  it('opens a direct Module Builder link using the Free Course ID without loading the module catalogue', async () => {
    const { default: ModuleBuilder } = await import('../page');
    render(<MemoryRouter initialEntries={['/curriculum/module-builder?freeCourse=FREE-1']}><ModuleBuilder /></MemoryRouter>);
    expect(await screen.findByLabelText('Course name')).toHaveValue('Independent course');
    expect(api.fetchFreeCourseAuthoringCourse).toHaveBeenCalledWith('FREE-1', expect.anything());
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
  it('opens the shared component editor and saves its content to the same canonical course', async () => {
    open();
    await userEvent.click(await screen.findByText('Read introduction'));
    const editor = await screen.findByRole('region', { name: 'Component editor' });
    expect(within(editor).getByLabelText('Component content')).toHaveValue('<p>Original reading</p>');
    expect(within(editor).queryByText('Expected OTJH hours')).not.toBeInTheDocument();
    expect(within(editor).queryByText('Coach validation')).not.toBeInTheDocument();
    expect(within(editor).queryByRole('combobox', { name: 'Assigned groups programme' })).not.toBeInTheDocument();
    fireEvent.change(within(editor).getByLabelText('Component content'), { target: { value: '<p>Updated reading</p>' } });
    fireEvent.change(within(editor).getByLabelText('Description'), { target: { value: '' } });
    await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
    await waitFor(() => expect(api.updateFreeCourseAuthoring).toHaveBeenCalledWith('FREE-1', expect.objectContaining({
      expectedRevision: 'fcv1:first', deletedWeekIds: [], deletedComponentIds: [],
      course: expect.objectContaining({ courseName: 'Independent course', coverImageUrl: '/cover.png', courseType: 'free' }),
      weeks: [expect.objectContaining({ freeCourseWeekId: 'W-1', legacyCopiedFromWeekId: 'TEMPLATE-7', summary: 'Keep summary', learningOutcomes: { outcome: 'Keep original shape' }, holidayNote: 'Keep holiday',
        components: [expect.objectContaining({ id: 'C-1', description: '', settings: expect.objectContaining({ readingContent: '<p>Updated reading</p>', resourceUrl: '/original.pdf', customSetting: { keep: true } }) })],
      })],
    })));
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('keeps the draft on failed saves and guards Back and closing the browser', async () => {
    vi.mocked(api.updateFreeCourseAuthoring).mockRejectedValueOnce(new Error('Save unavailable'));
    open();
    fireEvent.change(await screen.findByLabelText('Course name'), { target: { value: 'Changed name' } });
    const unload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);
    await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Save unavailable');
    expect(screen.getByLabelText('Course name')).toHaveValue('Changed name');
    await userEvent.click(screen.getByRole('button', { name: 'Back to free courses' }));
    expect(showCurriculumConfirm).toHaveBeenCalledWith(expect.objectContaining({ title: 'Discard unsaved changes?' }));
  });

  it('saves a new video without requesting a catalogue reorder or catalogue revision', async () => {
    const document = course();
    vi.mocked(api.updateFreeCourseAuthoring).mockImplementation(async (_id, input) => {
      const patch = input as ReturnType<typeof freeCourseSaveInput>;
      // The API requires a catalogue revision whenever a course reorder is requested.
      if ('displayOrder' in patch.course && !input.expectedCatalogueRevision) {
        throw new api.CurriculumApiError('expectedCatalogueRevision is required.', 428, '/authoring/');
      }
      const saved = structuredClone(document);
      saved.revision = 'fcv1:saved';
      saved.weeks[0].components.push({ ...patch.weeks[0].components[1], id: 'C-2' });
      return saved;
    });
    open();
    await screen.findByLabelText('Course name');
    await userEvent.click(await screen.findByRole('button', { name: 'Add component' }, { timeout: 10000 }));
    await userEvent.click(screen.getByRole('button', { name: /^Video/i }));
    const editor = await screen.findByRole('region', { name: 'Component editor' });
    fireEvent.change(within(editor).getByLabelText('Video URL'), { target: { value: 'https://www.youtube.com/watch?v=example' } });
    await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
    expect(await screen.findByText('Free course saved')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    const input = vi.mocked(api.updateFreeCourseAuthoring).mock.calls[0][1] as ReturnType<typeof freeCourseSaveInput>;
    expect(input.expectedRevision).toBe(document.revision);
    expect(input).not.toHaveProperty('expectedCatalogueRevision');
    expect(input.course).not.toHaveProperty('displayOrder');
    expect(input.course).not.toHaveProperty('courseId');
    expect(input.weeks[0].components[1]).toMatchObject({
      type: 'video', clientId: expect.any(String), displayOrder: 1,
      settings: expect.objectContaining({ videoUrl: 'https://www.youtube.com/watch?v=example' }),
    });
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('reports a missing course and retries reading without creating a module', async () => {
    vi.mocked(api.fetchFreeCourseAuthoringCourse).mockRejectedValueOnce(new Error('Free Course not found.'));
    open();
    expect(await screen.findByRole('alert')).toHaveTextContent('Free Course not found.');
    expect(screen.queryByRole('button', { name: /^(Save free course|Free course saved)$/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByLabelText('Course name')).toHaveValue('Independent course');
    expect(api.updateFreeCourseAuthoring).not.toHaveBeenCalled();
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('uploads a pending MP4 after saving its canonical ID and uses the returned revision on the next save', async () => {
    let saved = course();
    vi.mocked(api.updateFreeCourseAuthoring).mockImplementation(async (_id, input) => {
      const patch = input as ReturnType<typeof freeCourseSaveInput>;
      const video = patch.weeks[0].components[1];
      saved = structuredClone(course());
      saved.revision = 'fcv1:structure';
      saved.weeks[0].components.push({ ...video, id: 'C-VIDEO' });
      saved.clientIdMap = { components: { [video.clientId || 'C-VIDEO']: 'C-VIDEO' } };
      return saved;
    });
    vi.mocked(coachFetch).mockImplementation(async (url, options) => {
      if (options?.method !== 'POST') return new Response(JSON.stringify({ enabled: true, saved: false }));
      expect(String(url)).toContain('/videos/free_course/FREE-1/C-VIDEO/');
      expect((options.body as FormData).get('expectedRevision')).toBe('fcv1:structure');
      const uploaded = structuredClone(saved);
      uploaded.revision = 'fcv1:file';
      uploaded.weeks[0].components[1].settings = { videoUrl: '/curriculum_api/curriculum/uploads/videos/free_course/FREE-1/C-VIDEO/file.mp4', sourceType: 'HTML (MP4)' };
      return new Response(JSON.stringify({ savedSettings: uploaded.weeks[0].components[1].settings, course: uploaded, import: { status: 'queued' } }), { status: 202 });
    });
    open();
    await screen.findByLabelText('Course name');
    await userEvent.click(screen.getByRole('button', { name: 'Add component' }));
    await userEvent.click(screen.getByRole('button', { name: /^Video/i }));
    const picker = await screen.findByLabelText('Upload MP4 to LMS and Bunny');
    fireEvent.change(picker, { target: { files: [new File(['video'], 'lesson.mp4', { type: 'video/mp4' })] } });
    expect(screen.getByText(/lesson.mp4.*Selected/)).toBeInTheDocument();
    expect(vi.mocked(coachFetch).mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false);
    await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
    expect(await screen.findByText('Free course saved')).toBeInTheDocument();
    expect(screen.queryByText(/lesson.mp4.*Selected/)).not.toBeInTheDocument();
    expect(screen.getByLabelText('MP4 file URL')).toHaveValue('/curriculum_api/curriculum/uploads/videos/free_course/FREE-1/C-VIDEO/file.mp4');
    await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
    await waitFor(() => expect(api.updateFreeCourseAuthoring).toHaveBeenLastCalledWith('FREE-1', expect.objectContaining({ expectedRevision: 'fcv1:file', importVideoComponentIds: ['C-VIDEO'] })));
  });

  it('refreshes the selected video after each successful save even when the document revision is unchanged', async () => {
    const original = course();
    const videoUrl = 'https://www.youtube.com/watch?v=abcdefghijk';
    original.weeks[0].components[0] = { ...original.weeks[0].components[0], type: 'video', title: 'Retry video',
      settings: { videoUrl, sourceType: 'YouTube' } };
    vi.mocked(api.fetchFreeCourseAuthoringCourse).mockResolvedValue(original);
    let saves = 0;
    vi.mocked(api.updateFreeCourseAuthoring).mockImplementation(async () => { saves += 1; return original; });
    vi.mocked(coachFetch).mockImplementation(async () => new Response(JSON.stringify({ enabled: true, saved: true,
      import: { id: 'asset', status: saves ? 'queued' : 'failed',
        error: saves ? '' : 'YouTube still requires verification.' } })));
    open();
    await userEvent.click(await screen.findByText('Retry video', {}, { timeout: 10000 }));
    expect(await screen.findByRole('alert')).toHaveTextContent('YouTube still requires verification.');
    expect(coachFetch).toHaveBeenCalledTimes(1);
    for (const attempt of [1, 2]) {
      await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
      await waitFor(() => expect(coachFetch).toHaveBeenCalledTimes(attempt + 1));
      expect(await screen.findByText('Waiting to upload')).toBeVisible();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.queryByText('Stored on Bunny')).not.toBeInTheDocument();
      expect(api.updateFreeCourseAuthoring).toHaveBeenLastCalledWith('FREE-1', expect.objectContaining({
        expectedRevision: original.revision, importVideoComponentIds: ['C-1'],
      }));
    }
    expect(screen.getByLabelText('Video URL')).toHaveValue(videoUrl);
    expect(vi.mocked(coachFetch).mock.calls.every(([url, options]) =>
      String(url) === '/curriculum_api/curriculum/videos/free_course/FREE-1/C-1/' && !options?.method)).toBe(true);
  });

  it('keeps the last import result without a new status request when the course save fails', async () => {
    const original = course();
    original.weeks[0].components[0] = { ...original.weeks[0].components[0], type: 'video', title: 'Retry video',
      settings: { videoUrl: 'https://www.youtube.com/watch?v=abcdefghijk', sourceType: 'YouTube' } };
    vi.mocked(api.fetchFreeCourseAuthoringCourse).mockResolvedValue(original);
    vi.mocked(api.updateFreeCourseAuthoring).mockRejectedValue(new Error('Course save unavailable.'));
    vi.mocked(coachFetch).mockResolvedValue(new Response(JSON.stringify({ enabled: true, saved: true,
      import: { id: 'asset', status: 'failed', error: 'Previous import failed.' } })));
    open();
    await userEvent.click(await screen.findByText('Retry video', {}, { timeout: 10000 }));
    expect(await screen.findByText('Previous import failed.')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
    expect(await screen.findByText('Course save unavailable.')).toBeVisible();
    expect(screen.getByText('Previous import failed.')).toBeVisible();
    expect(coachFetch).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('Free course saved')).not.toBeInTheDocument();
  });

  it('retains a failed MP4 for retry without claiming that the file was saved', async () => {
    const original = course();
    original.weeks[0].components[0] = { ...original.weeks[0].components[0], type: 'video', title: 'Existing video', settings: { videoUrl: 'https://example.test/original.mp4' } };
    vi.mocked(api.fetchFreeCourseAuthoringCourse).mockResolvedValue(original);
    vi.mocked(api.updateFreeCourseAuthoring).mockResolvedValue({ ...original, revision: 'fcv1:structure' });
    vi.mocked(coachFetch).mockImplementation(async (_url, options) => new Response(JSON.stringify(options?.method === 'POST'
      ? { error: 'Storage unavailable' } : { enabled: true, saved: true }), { status: options?.method === 'POST' ? 503 : 200 }));
    open();
    await userEvent.click(await screen.findByText('Existing video'));
    fireEvent.change(await screen.findByLabelText('Upload MP4 to LMS and Bunny'), { target: { files: [new File(['video'], 'retry.mp4')] } });
    const unload = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);
    await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
    await waitFor(() => expect(screen.getAllByRole('alert').some(item => item.textContent?.includes('MP4 upload did not finish'))).toBe(true));
    expect(screen.getByText(/retry.mp4.*Selected/)).toBeInTheDocument();
    expect(screen.queryByText('Free course saved')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Video URL')).toHaveValue('https://example.test/original.mp4');
    await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
    await waitFor(() => expect(api.updateFreeCourseAuthoring).toHaveBeenLastCalledWith('FREE-1', expect.objectContaining({ expectedRevision: 'fcv1:structure' })));
  });

  it('adds self-study activities through the shared rail and saves new identities as client IDs', async () => {
    open();
    await screen.findByLabelText('Course name');
    await userEvent.click(screen.getByRole('button', { name: 'Add component' }));
    expect(screen.queryByRole('button', { name: /^Live Teams Session|^Live session/i })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Reading material/i }));
    await screen.findByRole('region', { name: 'Component editor' });
    await userEvent.click(screen.getByRole('button', { name: /^(Save free course|Free course saved)$/ }));
    await waitFor(() => expect(api.updateFreeCourseAuthoring).toHaveBeenCalled());
    const input = vi.mocked(api.updateFreeCourseAuthoring).mock.calls[0][1] as ReturnType<typeof freeCourseSaveInput>;
    expect(input.weeks[0].components[0].id).toBe('C-1');
    expect(input.weeks[0].components[1]).toMatchObject({ id: undefined, clientId: expect.any(String), expectedOtjh: expect.any(Number), type: 'reading' });
  });

  it('uses the canonical quiz editor and never reads the programme quiz catalogue', async () => {
    const document = course();
    document.weeks[0].components[0] = { ...document.weeks[0].components[0], type: 'quiz', title: 'Knowledge check', settings: { linkedQuizId: 7, manualUnlock: true } };
    vi.mocked(api.fetchFreeCourseAuthoringCourse).mockResolvedValue(document);
    open();
    await userEvent.click(await screen.findByText('Knowledge check'));
    expect(await screen.findByRole('button', { name: 'Edit quiz' })).toBeInTheDocument();
    expect(screen.getByLabelText('Manual unlock')).toBeChecked();
    expect(globalThis.fetch).not.toHaveBeenCalled();
    expect(api.createFreeCourseQuiz).not.toHaveBeenCalled();
  });
});

it('saves explicit deletions, preserves existing ownership and keeps newly added weeks independent', () => {
  const original = course();
  const draft = structuredClone(original);
  draft.weeks = [newFreeCourseWeek(0)];
  const input = freeCourseSaveInput(original, draft);
  expect(input.deletedWeekIds).toEqual(['W-1']);
  expect(input.deletedComponentIds).toEqual(['C-1']);
  expect(input.weeks[0]).toMatchObject({ freeCourseWeekId: undefined, clientId: expect.any(String), legacyCopiedFromWeekId: null });
  expect(original).toEqual(course());
});

it('restricts return links to catalogue screens', () => {
  expect(freeCourseReturnTo('https://elsewhere.example')).toBe('/curriculum/module-builder?catalogue=free');
  expect(freeCourseReturnTo('/curriculum/module-builder?freeCourse=OTHER&q=Reading&catalogue=free')).toBe('/curriculum/module-builder?q=Reading&catalogue=free');
});
