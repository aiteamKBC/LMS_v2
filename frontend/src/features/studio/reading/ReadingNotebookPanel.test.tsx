import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReadingNote } from '@/api/readingWorkspaces';
import { ReadingNotebookPanel } from './ReadingNotebookPanel';

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it('downloads the written note as Note Name without details or passages', async () => {
  const notes: ReadingNote[] = [
    { id: 'n1', text: 'My note\nSecond line', passage: 'Selected text', createdAt: '2026-06-01T12:00:00Z', updatedAt: '2026-07-01T23:30:00Z' },
    { id: 'n2', text: 'ملاحظة بدون اقتباس' },
  ];
  const before = structuredClone(notes);
  const create = vi.fn<(blob: Blob) => string>(() => 'blob:synthetic-notes');
  const revoke = vi.fn();
  vi.stubGlobal('URL', class extends URL { static createObjectURL = create; static revokeObjectURL = revoke; });
  let filename = '';
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { filename = this.download; });
  const save = vi.fn();
  render(<ReadingNotebookPanel title="Case document" weekName="Week 01: Stakeholders"
    notebook={{ status: 'saved', notes, message: '', latest: null, save, retry: vi.fn(), acceptLatest: vi.fn() }}
    passage="Unsaved selection" onUseSelection={vi.fn()} onClearPassage={vi.fn()} />);
  fireEvent.change(screen.getByLabelText(/Add a note/), { target: { value: 'Unsaved draft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Download my notes' }));
  const blob = create.mock.calls[0][0];
  const contents = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result)); reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
  expect(contents).toBe('Week Name: Week 01: Stakeholders\nNote Name: My note\nSecond line\nDate: 02/07/2026\n\n---\n\nWeek Name: Week 01: Stakeholders\nNote Name: ملاحظة بدون اقتباس\nDate: Not available\n');
  expect(blob.type).toBe('text/plain;charset=utf-8');
  expect(filename).toBe('Case-document-notes.txt');
  expect(revoke).toHaveBeenCalledWith('blob:synthetic-notes');
  expect(notes).toEqual(before);
  expect(save).not.toHaveBeenCalled();
  expect(screen.getByLabelText(/Add a note/)).toHaveValue('Unsaved draft');
});
