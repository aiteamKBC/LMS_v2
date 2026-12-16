import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DocumentNotebooks } from './DocumentNotebooks';
import { noteHighlightRange } from './noteHighlights';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const documents = [{ url: '/curriculum_api/curriculum/uploads/case.pdf', title: 'Case' }, { url: '/curriculum_api/curriculum/uploads/walkthrough.pdf', title: 'Walkthrough' }];

it('keeps document versions, editor drafts and saves separate when switching documents', async () => {
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    const document = new URL(url, 'http://local').searchParams.get('document');
    const version = document === documents[0].url ? 'a'.repeat(64) : 'b'.repeat(64);
    return new Response(JSON.stringify({ componentId: 'READ', documentVersion: version, revision: 1,
      notes: init?.body ? JSON.parse(String(init.body)).notes : [], updatedAt: null }));
  });
  vi.stubGlobal('fetch', fetcher);
  render(<DocumentNotebooks kind="apprenticeship" learnerId="42" componentId="READ" enabled documents={documents} root={{ current: null }} />);
  await screen.findByRole('textbox', { name: /Add a note/ });
  fireEvent.change(screen.getByRole('textbox', { name: /Add a note/ }), { target: { value: 'Unsaved case note' } });
  fireEvent.change(screen.getByRole('combobox'), { target: { value: documents[1].url } });
  expect(screen.getByRole('textbox', { name: /Add a note/ })).toHaveValue('');
  fireEvent.change(screen.getByRole('textbox', { name: /Add a note/ }), { target: { value: 'Walkthrough note' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save note' }));
  await waitFor(() => expect(fetcher.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(true));
  const [url, init] = fetcher.mock.calls.find(([, init]) => init?.method === 'PUT')!;
  expect(new URL(url, 'http://local').searchParams.get('document')).toBe(documents[1].url);
  expect(JSON.parse(String(init?.body))).toMatchObject({ documentVersion: 'b'.repeat(64), notes: [{ text: 'Walkthrough note' }] });
  fireEvent.change(screen.getByRole('combobox'), { target: { value: documents[0].url } });
  expect(screen.getByRole('textbox', { name: /Add a note/ })).toHaveValue('Unsaved case note');
});

it('never projects an identical passage onto another document, including after reordering', () => {
  const root = document.createElement('div');
  root.innerHTML = documents.map(file => `<div data-reading-document="${file.url}"><div data-reading-text data-pdf-reading-text data-reading-page="1">Same passage</div></div>`).join('');
  const note = { id: 'n1', text: 'Note', passage: 'Same passage', anchor: { surface: 'pdf:0:1', start: 0, end: 12, prefix: '', suffix: '' } };
  const first = root.firstElementChild!;
  expect(first.contains(noteHighlightRange(root, note, documents[0].url)!.startContainer)).toBe(true);
  root.append(first);
  expect(first.contains(noteHighlightRange(root, note, documents[0].url)!.startContainer)).toBe(true);
  first.remove();
  expect(noteHighlightRange(root, note, documents[0].url)).toBeNull();
});

it('does not request any private notebook in a staff preview', () => {
  const fetcher = vi.fn(); vi.stubGlobal('fetch', fetcher);
  render(<DocumentNotebooks kind="commercial" learnerId="42" componentId="READ" enabled={false} documents={documents} root={{ current: null }} />);
  expect(fetcher).not.toHaveBeenCalled();
});
