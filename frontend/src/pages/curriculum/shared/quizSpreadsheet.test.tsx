import type { ReactNode } from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as XLSX from 'xlsx';
import { GuidedQuizUpload } from '../week-builder/GuidedQuizUpload';
import QuizWorkspace from '../quiz-xml/page';
import Checkpoints from '../checkpoints/page';
import { checkQuizSpreadsheet } from './quizSpreadsheet';

vi.mock('@/components/feature/WorkspaceShell', () => ({
  WorkspaceShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock('@/components/feature/WorkspaceHeroBanner', () => ({ WorkspaceHeroBanner: () => null }));
vi.mock('@/hooks/useToast', () => ({ useToast: () => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn() }) }));
vi.mock('@/api/curriculum', () => ({ fetchWeeks: vi.fn() }));

const header = 'Question Type,Question,Option A,Option B,Correct Answer';
const valid = header + '\nsingle_choice,Pick blue,Red,Blue,B';
const mismatch = header + ',Case Study,Explanation A\nChoose the correct answer,Pick blue,Red,Blue,B,,Incorrect\nCase scenario,Pick red,Red,Blue,A,Context,Correct';
const csvFile = (text: string) => new File([text], 'questions.csv', { type: 'text/csv' });

function chooseFile(file: File) {
  const extension = file.name.slice(file.name.lastIndexOf('.'));
  fireEvent.change(document.querySelector('input[type=file][accept*="' + extension + '"]')!, { target: { files: [file] } });
}

const request = vi.fn(async () => Response.json({ results: [], programmes: [], modulesByProgramme: {} }));

beforeEach(() => {
  vi.stubGlobal('AppIcon', () => null);
  vi.stubGlobal('fetch', request);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  request.mockClear();
});

describe('Quiz spreadsheet checks', () => {
  it('checks every type, reports spreadsheet rows and protects ignored fields', async () => {
    const check = await checkQuizSpreadsheet(csvFile(mismatch), 'csv');
    expect(check.level).toBe('error');
    expect(check.detail).toContain('Row 2 — “Choose the correct answer”');
    expect(check.detail).toContain('Row 3 — “Case scenario”');
    expect(check.detail).toContain('single_choice');
    expect(check.detail).toContain('Case Study');
    expect(check.detail).toContain('feedback');
    expect((await checkQuizSpreadsheet(csvFile(mismatch.replace('Case scenario', 'single_choice')
      .replace('Choose the correct answer', 'single_choice')), 'csv')).level).toBe('error');
  });

  it('supports quoted records, existing type aliases, empty defaults and non-choice rows', async () => {
    const rows = [header, ',First,Yes,No,A', 'Single-Choice,"One, ""two""\nthree",Red,Blue,B',
      'multiplechoice,Which?,First,Second,"A,B"', 'match,Pairs,X -> Y,Y -> Z,', 'fill_blank,Fill,,,Example'];
    const result = await checkQuizSpreadsheet(csvFile(rows.join('\r\n')), 'csv');
    expect(result.level).toBe('ok');
    expect(result.stats).toEqual([{ label: 'Rows', value: '5' }]);
  });

  it('uses nonempty question and answer aliases per row regardless of column order', async () => {
    const csv = [
      'stem,question,option_a,option_b,answer,correct_answer',
      ',Pick blue,Red,Blue,,B',
      'Pick red,,Red,Blue,A,',
    ].join('\n');
    expect(await checkQuizSpreadsheet(csvFile(csv), 'csv')).toMatchObject({
      level: 'ok', stats: [{ label: 'Rows', value: '2' }],
    });
  });

  it('counts aliases of the same option once and checks fallback question types', async () => {
    const columns = 'question,option_a,option 1,option_b,correct_answer,question_type,question type\n';
    const duplicate = await checkQuizSpreadsheet(csvFile(columns + 'Pick,Red,Red,,A,,'), 'csv');
    expect(duplicate.detail).toContain('at least two options');
    const unsupported = await checkQuizSpreadsheet(csvFile(columns + 'Pick,Red,,Blue,A,,MCQ'), 'csv');
    expect(unsupported.detail).toContain('MCQ');
  });

  it.each([true, false])('validates the active second Excel sheet when it is valid: %s', async activeValid => {
    const workbook = XLSX.utils.book_new();
    const questions = XLSX.utils.aoa_to_sheet(valid.split('\n').map(line => line.split(',')));
    const instructions = XLSX.utils.aoa_to_sheet([['Instructions']]);
    XLSX.utils.book_append_sheet(workbook, activeValid ? instructions : questions, 'First');
    XLSX.utils.book_append_sheet(workbook, activeValid ? questions : instructions, 'Second');
    // SheetJS writes the second tab as active when the first is hidden.
    workbook.Workbook = { Sheets: [{ Hidden: 1 }, { Hidden: 0 }] };
    const file = new File([XLSX.write(workbook, { type: 'array', bookType: 'xlsx' })], 'active.xlsx');
    expect((await checkQuizSpreadsheet(file, 'excel')).level).toBe(activeValid ? 'ok' : 'error');
  });

  it('checks question types in grouped layouts without counting options as questions', async () => {
    const grouped = 'question_id,question_text,option_text,is_correct,question_type\n1,Pick red,Red,1,single\n1,Pick red,Blue,0,single';
    expect((await checkQuizSpreadsheet(csvFile(grouped), 'csv')).stats).toEqual([{ label: 'Questions', value: '1' }]);
    expect((await checkQuizSpreadsheet(csvFile(grouped + '\n2,Other,Green,1,MCQ'), 'csv')).detail).toContain('Row 4');
  });

  it('reports missing headers, questions, options and keys before submitting', async () => {
    for (const text of ['', 'title,options\nQuiz,A', header, header + '\nsingle,Pick,Red,,A', header + '\nsingle,Pick,Red,Blue,']) {
      expect((await checkQuizSpreadsheet(csvFile(text), 'csv')).level).toBe('error');
    }
  });

  it.each(['csv', 'excel'] as const)('blocks an invalid %s before upload and lets the author download and use the template', async format => {
    const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, XLSX.utils.aoa_to_sheet(mismatch.split('\n').map(line => line.split(','))), 'Quiz');
    const badFile = format === 'csv' ? csvFile(mismatch)
      : new File([XLSX.write(workbook, { type: 'array', bookType: 'xlsx' })], 'questions.xlsx');
    const download = vi.fn((_blob: Blob) => 'blob:template');
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = download;
      static revokeObjectURL = vi.fn();
    });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const linked = vi.fn();
    render(<GuidedQuizUpload open onClose={vi.fn()} onUploaded={linked}
      scope={{ programmeId: '12', programmeName: 'Programme', moduleName: 'Module' }} />);
    const label = format === 'csv' ? 'CSV' : 'Excel';
    fireEvent.click(screen.getByText(label));
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    chooseFile(badFile);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Case scenario');
    const next = screen.getByRole('button', { name: 'Continue to details' });
    expect(next).toBeDisabled();
    fireEvent.click(within(alert).getByRole('button', { name: 'Download ' + label + ' template' }));
    const filename = format === 'csv' ? 'quiz-template.csv' : 'quiz-template.xlsx';
    expect(click.mock.instances[0]).toHaveProperty('download', filename);
    expect(request).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Replace' }));
    chooseFile(new File([download.mock.calls[0][0]], filename));
    await waitFor(() => expect(next).toBeEnabled());
    expect(screen.getByText(label + ' — 2 questions')).toBeVisible();
    fireEvent.click(next);
    request.mockResolvedValueOnce(Response.json({ error: 'Question 1: Choose a supported question type before publishing.' }, { status: 400 }));
    fireEvent.click(screen.getByRole('button', { name: 'Upload & link quiz' }));
    const failure = await screen.findByRole('alert');
    expect(failure).not.toHaveTextContent('before publishing');
    expect(within(failure).getByRole('button', { name: 'Download ' + label + ' template' })).toBeVisible();
    expect(linked).not.toHaveBeenCalled();
    const saved = { id: 12, questions: 2, schemaValid: true };
    request.mockResolvedValueOnce(Response.json(saved, { status: 201 }));
    fireEvent.click(screen.getByRole('button', { name: 'Upload & link quiz' }));
    await waitFor(() => expect(linked).toHaveBeenCalledWith(saved));
    expect(request).toHaveBeenCalledWith('/quiz_api/quizzes/', expect.objectContaining({ method: 'POST', body: expect.any(FormData) }));
  });

  it.each([
    { name: 'Quiz Workspace', Page: QuizWorkspace, open: 'Upload Quiz File', save: 'Save Quiz' },
    { name: 'Checkpoints', Page: Checkpoints, open: 'Upload checkpoint quiz', save: 'Save checkpoint' },
  ])('protects $name and clears the error when a corrected file is chosen', async ({ Page, open, save }) => {
    render(<MemoryRouter><Page /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: open }));
    chooseFile(csvFile(mismatch));
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByRole('button', { name: 'Download CSV template' })).toBeVisible();
    const submit = screen.getByRole('button', { name: save });
    expect(submit).toBeDisabled();
    fireEvent.submit(submit.closest('form')!);
    expect(request).not.toHaveBeenCalledWith('/quiz_api/quizzes/', expect.objectContaining({ method: 'POST' }));
    chooseFile(csvFile(valid));
    await waitFor(() => expect(submit).toBeEnabled());
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
