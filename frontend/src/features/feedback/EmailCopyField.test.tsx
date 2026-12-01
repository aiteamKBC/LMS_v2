import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { EmailCopyField } from './EmailCopyField';

afterEach(cleanup);
function open(initial = 'Hello {{recipient_name}},', maxLength = 10000, multiline = true) {
  const changed = vi.fn();
  function Harness() {
    const [value, setValue] = useState(initial);
    return <EmailCopyField label="Message" value={value} disabled={false} multiline={multiline} maxLength={maxLength} onChange={next => { changed(next); setValue(next); }} />;
  }
  render(<Harness />);
  return { editor: screen.getByRole('textbox', { name: 'Message' }), changed };
}
function select(editor: HTMLElement, start: Node, from: number, end = start, to = from) {
  const range = document.createRange(); range.setStart(start, from); range.setEnd(end, to);
  const selection = window.getSelection()!; selection.removeAllRanges(); selection.addRange(range);
  fireEvent.mouseUp(editor);
}

it('shows named protected chips and preserves existing whitespace in stored fields', () => {
  const { editor, changed } = open('Hi {{ recipient_name }}, about {{form_title}}');
  expect(editor).toHaveTextContent('Hi Recipient name, about Form title');
  expect(editor).not.toHaveTextContent('{{');
  for (const chip of editor.querySelectorAll('[data-email-variable]')) expect(chip).toHaveAttribute('contenteditable', 'false');
  expect(changed).not.toHaveBeenCalled();
});

it('inserts a complete variable at the selected caret without removing surrounding text', () => {
  const { editor, changed } = open('Hello friend');
  select(editor, editor.firstChild!, 6);
  fireEvent.click(screen.getByRole('button', { name: 'Insert recipient name into Message' }));
  expect(changed).toHaveBeenLastCalledWith('Hello {{recipient_name}}friend');
  expect(editor).toHaveTextContent('Hello Recipient namefriend');
});

it('replaces a selected range with a whole variable', () => {
  const { editor, changed } = open('Hello friend!');
  select(editor, editor.firstChild!, 6, editor.firstChild!, 12);
  fireEvent.click(screen.getByRole('button', { name: 'Insert form title into Message' }));
  expect(changed).toHaveBeenLastCalledWith('Hello {{form_title}}!');
});

it('pastes plain text and recognises complete variables without importing clipboard HTML', () => {
  const { editor, changed } = open('');
  fireEvent.paste(editor, { clipboardData: { getData: (type: string) => type === 'text/plain' ? 'For {{form_title}} <b>plain</b>' : '<img src=x onerror=alert(1)>' } });
  expect(changed).toHaveBeenLastCalledWith('For {{form_title}} <b>plain</b>');
  expect(editor.querySelector('[data-email-variable="form_title"]')).toBeInTheDocument();
  expect(editor.querySelector('img, b')).not.toBeInTheDocument();
});

it('cuts a partial selection inside a chip as one complete field and supports undo/redo', () => {
  const { editor, changed } = open('Hi {{recipient_name}}!');
  const chip = editor.querySelector('[data-email-variable]')!;
  select(editor, chip.firstChild!, 2, chip.firstChild!, 5);
  const setData = vi.fn();
  fireEvent.cut(editor, { clipboardData: { setData } });
  expect(setData).toHaveBeenCalledWith('text/plain', '{{recipient_name}}');
  expect(changed).toHaveBeenLastCalledWith('Hi !');
  fireEvent.keyDown(editor, { key: 'z', ctrlKey: true });
  expect(changed).toHaveBeenLastCalledWith('Hi {{recipient_name}}!');
  expect(editor.querySelector('[data-email-variable]')).toHaveAttribute('contenteditable', 'false');
  fireEvent.keyDown(editor, { key: 'z', ctrlKey: true, shiftKey: true });
  expect(changed).toHaveBeenLastCalledWith('Hi !');
});

it('never truncates a variable to satisfy a length limit', () => {
  const { editor, changed } = open('Hello', 10);
  fireEvent.click(screen.getByRole('button', { name: 'Insert form title into Message' }));
  expect(editor).toHaveTextContent('Hello'); expect(changed).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent('at most 10 characters');
});

it('rejects malformed pasted variables visibly while preserving the draft for correction', () => {
  const { editor, changed } = open('');
  fireEvent.paste(editor, { clipboardData: { getData: () => '{{form_title}' } });
  expect(changed).toHaveBeenLastCalledWith('{{form_title}');
  expect(editor).toHaveAttribute('aria-invalid', 'true');
  expect(screen.getByRole('alert')).toHaveTextContent('personalised field is incomplete');
});

it('preserves ordinary braces in text that is not a personalised field', () => {
  const { editor, changed } = open('');
  fireEvent.paste(editor, { clipboardData: { getData: () => 'We discussed sets {a, b}.' } });
  expect(changed).toHaveBeenLastCalledWith('We discussed sets {a, b}.');
  expect(editor).toHaveAttribute('aria-invalid', 'false');
});

it('handles multiline Enter and keeps subjects on a single line', () => {
  const { editor, changed } = open('Hello');
  select(editor, editor.firstChild!, 5);
  fireEvent.keyDown(editor, { key: 'Enter' });
  expect(changed).toHaveBeenLastCalledWith('Hello\n');
  cleanup();
  const subject = open('Hello', 255, false);
  select(subject.editor, subject.editor.firstChild!, 5);
  fireEvent.keyDown(subject.editor, { key: 'Enter' });
  expect(subject.changed).not.toHaveBeenCalled();
  fireEvent.paste(subject.editor, { clipboardData: { getData: () => '\nWorld' } });
  expect(subject.changed).toHaveBeenLastCalledWith('Hello World');
});

it('waits until composition completes before emitting a draft', () => {
  const { editor, changed } = open('');
  fireEvent.compositionStart(editor);
  editor.textContent = 'Synthetic composed text'; fireEvent.input(editor);
  expect(changed).not.toHaveBeenCalled();
  fireEvent.compositionEnd(editor);
  expect(changed).toHaveBeenLastCalledWith('Synthetic composed text');
});

it('does not allow edits or insertions while disabled', () => {
  const changed = vi.fn();
  render(<EmailCopyField label="Subject" value="Hello {{form_title}}" disabled maxLength={255} onChange={changed} />);
  const editor = screen.getByRole('textbox', { name: 'Subject' });
  expect(editor).toHaveAttribute('contenteditable', 'false');
  expect(screen.getByRole('button', { name: 'Insert form title into Subject' })).toBeDisabled();
  fireEvent.input(editor);
  expect(changed).not.toHaveBeenCalled();
});
