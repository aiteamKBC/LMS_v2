import { useEffect, useState } from 'react';
import * as XLSX from 'xlsx';
import type { ValidationResult } from '../week-builder/GuidedQuizUpload.helpers';

export type SpreadsheetFormat = 'csv' | 'excel';
export const MAX_TEXT_PARSE_BYTES = 6 * 1024 * 1024;

export function spreadsheetFormat(file: File | null): SpreadsheetFormat | null {
  if (!file) return null;
  if (/\.csv$/i.test(file.name)) return 'csv';
  return /\.xls[mx]$/i.test(file.name) ? 'excel' : null;
}

export function downloadTemplateFile(filename: string, content: string | ArrayBuffer, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

// Generate both downloads from the same example rows.
const TEMPLATE_ROWS = [
  ['question_type', 'question', 'option_a', 'option_b', 'option_c', 'option_d', 'option_e', 'correct_answer', 'feedback', 'quiz_title', 'programme', 'module'],
  ['single_choice', 'What is paid social?', 'Organic post', 'Sponsored content', 'Employee post', 'Newsletter', '', 'B', 'Paid social uses ad spend.', 'Social Media Quiz', 'Marketing Exec L4', 'Organic vs Paid'],
  ['multiple_choice', 'Which are paid channels?', 'Meta Ads', 'Google Ads', 'Blog post', 'Organic reel', '', 'A,B', 'Paid channels use ad spend.', 'Social Media Quiz', 'Marketing Exec L4', 'Organic vs Paid'],
];

export function downloadQuizTemplate(format: SpreadsheetFormat) {
  const worksheet = XLSX.utils.aoa_to_sheet(TEMPLATE_ROWS);
  if (format === 'csv') {
    downloadTemplateFile('quiz-template.csv', XLSX.utils.sheet_to_csv(worksheet), 'text/csv;charset=utf-8');
    return;
  }
  const workbook = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(workbook, worksheet, 'Quiz');
  const data = XLSX.write(workbook, { type: 'array', bookType: 'xlsx', compression: true });
  downloadTemplateFile('quiz-template.xlsx', data, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
}

// Keep the existing CSV importer aliases, including its blank single-choice default.
// A description or a correct-answer count cannot determine an unknown question type.
const types = ['single_choice', 'multiple_choice', 'true_false', 'matching', 'image_matching', 'keywords', 'fill_gap', 'ordering'];
const aliases = new Map([
  ['single', 'single_choice'], ['singlechoice', 'single_choice'],
  ['multi_choice', 'multiple_choice'], ['multiple', 'multiple_choice'], ['multiplechoice', 'multiple_choice'],
  ['truefalse', 'true_false'], ['fill_blank', 'fill_gap'], ['fill_in_the_gap', 'fill_gap'],
  ['fillinthegap', 'fill_gap'], ['image', 'image_matching'], ['imagematching', 'image_matching'],
  ['match', 'matching'], ['keyword', 'keywords'], ['order', 'ordering'],
]);

function invalid(detail: string): ValidationResult {
  return { level: 'error', title: 'Use the quiz template before uploading', detail };
}

function checkRows(rows: unknown[][], label: string): ValidationResult {
  const headers = (rows[0] || []).map(value => String(value ?? '').trim().toLowerCase());
  const grouped = ['question_id', 'question_text', 'option_text', 'is_correct'].every(key => headers.includes(key));
  // Match _extract_csv_questions: resolve aliases in importer order for each row.
  const positions = new Map(headers.map((name, index) => [name, index]));
  const columns = (...names: string[]) => names.map(name => positions.get(name)).filter(i => i !== undefined);
  const question = grouped ? columns('question_text', 'question')
    : columns('question title', 'question_title', 'question', 'question_text', 'question text', 'stem');
  if (!question.length) return invalid('Add a question column or use the grouped layout with question_id, question_text, option_text and is_correct.');

  const typeColumn = grouped ? columns('question_type') : columns('question_type', 'question type');
  const id = columns('question_id', 'id');
  const option = columns('option_text', 'answer_text');
  const correct = grouped ? columns('is_correct') : columns('correct_answer', 'correct answer', 'answer', 'correct');
  const options = ['a', 'b', 'c', 'd', 'e'].map((letter, i) =>
    columns('option ' + (i + 1), 'option_' + (i + 1), 'option_' + letter, 'option ' + letter, ...(i < 4 ? [letter] : [])));
  const scenario = columns('case_study', 'case study');
  const explanations = headers.flatMap((key, i) => /^explanation[ _][a-e]$/.test(key) ? [i] : []);
  const groups = new Map<string, { row: number; marked: boolean }>();
  const unknownTypes = new Map<string, number[]>();
  const problems: string[] = [];
  let hasScenario = false;
  let hasExplanations = false;
  let count = 0;
  for (let index = 1; index < rows.length; index++) {
    const row = rows[index];
    if (!row.some(value => String(value ?? '').trim())) continue;
    const cell = (indices: number[]) => {
      for (const i of indices) {
        const value = String(row[i] ?? '').trim();
        if (value) return value;
      }
      return '';
    };
    const number = index + 1;
    hasScenario ||= !!cell(scenario);
    hasExplanations ||= !!cell(explanations);
    if (!cell(question)) {
      if (grouped || cell(correct) || options.some(cell)) problems.push('Row ' + number + ' needs question text.');
      continue;
    }
    count++;
    const raw = cell(typeColumn);
    const key = raw.toLowerCase().replace(/[ -]/g, '_') || 'single_choice';
    const type = aliases.get(key) ?? key;
    if (!types.includes(type)) {
      const numbers = unknownTypes.get(raw) ?? [];
      numbers.push(number);
      unknownTypes.set(raw, numbers);
      continue;
    }
    if (grouped) {
      if (!cell(id) || !cell(option)) {
        problems.push('Row ' + number + ' needs question_id and option_text.');
        continue;
      }
      // Matching pairs are their own answer key in the grouped importer.
      const group = groups.get(cell(id)) ?? { row: number, marked: type === 'matching' || type === 'image_matching' };
      group.marked ||= ['yes', 'true', '1', 'y', 'correct'].includes(cell(correct).toLowerCase());
      groups.set(cell(id), group);
    } else if (['single_choice', 'multiple_choice', 'true_false'].includes(type)) {
      if (options.filter(cell).length < 2) problems.push('Row ' + number + ' needs at least two options.');
      if (!cell(correct)) problems.push('Row ' + number + ' needs a correct_answer.');
    } else if (type === 'fill_gap' && !cell(correct)) {
      problems.push('Row ' + number + ' needs a correct_answer.');
    }
  }

  for (const group of groups.values()) {
    if (!group.marked) problems.push('Mark is_correct for the question starting on row ' + group.row + '.');
  }
  const guidance: string[] = [];
  if (unknownTypes.size) {
    const examples = Array.from(unknownTypes).slice(0, 3).map(([value, numbers]) => {
      const first = numbers[0];
      const last = numbers[numbers.length - 1];
      const location = numbers.length === 1 ? 'Row ' + first
        : last - first + 1 === numbers.length ? 'Rows ' + first + '–' + last
        : 'Row ' + first + ' and ' + (numbers.length - 1) + ' more';
      return location + ' — “' + value.slice(0, 70) + '”';
    });
    guidance.push('Unsupported question_type values. ' + examples.join('. ') + '.' + (unknownTypes.size > 3 ? ' More types need attention.' : ''));
    guidance.push('Use single_choice for one correct option or multiple_choice for several. Other supported types are ' + types.slice(2).join(', ') + '.');
  }
  if (hasScenario) guidance.push('Move each Case Study into the question before the question text.');
  if (hasExplanations) guidance.push('Combine the separate option explanations (Explanation A, B, etc.) in one feedback cell per question.');
  if (problems.length) guidance.push(problems.slice(0, 3).join(' ') + (problems.length > 3 ? ' More rows need attention.' : ''));
  if (guidance.length) return invalid(guidance.join('\n'));
  if (!count) return invalid('Add at least one question below the header row.');
  const total = grouped ? groups.size : count;
  return {
    level: 'ok',
    title: label + ' — ' + total + (total === 1 ? ' question' : ' questions'),
    detail: 'The structure matches. Answer keys are checked again when you upload.',
    stats: [{ label: grouped ? 'Questions' : 'Rows', value: String(total) }],
  };
}

export async function checkQuizSpreadsheet(file: File, format: SpreadsheetFormat): Promise<ValidationResult> {
  if (!file.size) return invalid('This file is empty. Add a header row and your questions.');
  if (file.size > MAX_TEXT_PARSE_BYTES) {
    return { level: 'warn', title: 'File is large', detail: 'Skipped the on-device structure check. The server will validate the file on upload.' };
  }
  try {
    const csv = format === 'csv';
    if (!csv) {
      const signature = new Uint8Array(await file.slice(0, 2).arrayBuffer());
      if (signature[0] !== 0x50 || signature[1] !== 0x4b) {
        return invalid('Choose an Excel workbook saved as .xlsx or .xlsm.');
      }
    }
    // Read CSV records, including commas, escaped quotes and newlines in quoted cells.
    const book = csv
      ? XLSX.read(await file.text(), { type: 'string', raw: true, FS: ',' })
      : XLSX.read(await file.arrayBuffer(), { type: 'array' });
    // SheetJS exposes OOXML workbookView in WBView at runtime. The importer reads workbook.active.
    const metadata = book.Workbook as { WBView?: { activeTab?: number }[] } | undefined;
    const active = csv ? 0 : metadata?.WBView?.[0]?.activeTab ?? 0;
    const sheet = book.Sheets[book.SheetNames[active]];
    if (!sheet) return invalid(csv ? 'Add a header row and your questions.' : 'Select the quiz sheet and save the workbook before uploading.');
    const rows = XLSX.utils.sheet_to_json<unknown[]>(sheet, { header: 1, blankrows: true, defval: '', range: 0 });
    return checkRows(rows, csv ? 'CSV' : 'Excel');
  } catch {
    return invalid('Could not read this file. Save a new copy in the selected format and try again.');
  }
}

export function useQuizSpreadsheet(file: File | null) {
  const format = spreadsheetFormat(file);
  const [checked, setChecked] = useState<{ file: File; result: ValidationResult } | null>(null);
  useEffect(() => {
    if (!file || !format) return;
    let active = true;
    void checkQuizSpreadsheet(file, format).then(result => {
      if (active) setChecked({ file, result });
    });
    return () => { active = false; };
  }, [file, format]);

  const result = checked?.file === file ? checked?.result : null;
  const pending = !!format && !result;
  return { format, result, blocked: pending || result?.level === 'error' };
}
