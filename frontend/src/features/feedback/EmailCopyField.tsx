import { useEffect, useId, useRef, useState } from 'react';
import { emailVariables as variables, emailTokenFor as tokenFor, emailCopyProblem } from './emailCopyVariables';

function readCopy(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) return node.textContent ?? '';
  if (node instanceof HTMLElement) {
    const variable = variables.find(item => item.key === node.dataset.emailVariable);
    if (variable) return node.dataset.originalToken || tokenFor(variable);
    if (node.tagName === 'BR') return '\n';
  }
  let value = '';
  for (const child of node.childNodes) {
    if (child instanceof HTMLElement && /^(DIV|P|LI)$/.test(child.tagName) && value && !value.endsWith('\n')) value += '\n';
    value += readCopy(child);
  }
  return value;
}

function copyFragment(value: string) {
  const fragment = document.createDocumentFragment();
  const pattern = /\{\{\s*(recipient_name|form_title)\s*\}\}/g;
  let end = 0;
  for (const match of value.matchAll(pattern)) {
    fragment.append(document.createTextNode(value.slice(end, match.index)));
    const variable = variables.find(item => item.key === match[1])!;
    const chip = document.createElement('span');
    chip.setAttribute('contenteditable', 'false');
    chip.draggable = false;
    chip.dataset.emailVariable = variable.key;
    chip.dataset.originalToken = match[0];
    chip.textContent = variable.label;
    chip.title = `${variable.label} — filled automatically for each email`;
    chip.className = 'mx-0.5 inline-block rounded-md border border-primary-200 bg-primary-50 px-1.5 py-0.5 text-xs font-semibold text-primary-800 align-baseline select-all';
    fragment.append(chip);
    end = match.index! + match[0].length;
  }
  fragment.append(document.createTextNode(value.slice(end)));
  return fragment;
}

function parentChip(node: Node) {
  return (node instanceof Element ? node : node.parentElement)?.closest<HTMLElement>('[data-email-variable]');
}

export function EmailCopyField({ label, value, onChange, disabled, multiline = false, maxLength }: {
  label: string; value: string; onChange: (value: string) => void; disabled: boolean;
  multiline?: boolean; maxLength: number;
}) {
  const id = useId();
  const editor = useRef<HTMLDivElement>(null);
  const lastValue = useRef<string | null>(null);
  const selection = useRef<Range | null>(null);
  const composing = useRef(false);
  const history = useRef<string[]>([value]);
  const historyIndex = useRef(0);
  const [limitError, setLimitError] = useState('');
  const problem = emailCopyProblem(value) || limitError;

  function rememberSelection() {
    const selected = window.getSelection();
    if (selected?.rangeCount && editor.current?.contains(selected.anchorNode) && editor.current.contains(selected.focusNode)) {
      selection.current = selected.getRangeAt(0).cloneRange();
    }
  }

  function caretAtEnd() {
    const range = document.createRange();
    range.selectNodeContents(editor.current!); range.collapse(false);
    const selected = window.getSelection(); selected?.removeAllRanges(); selected?.addRange(range);
    selection.current = range;
  }

  function paint(next: string) {
    editor.current?.replaceChildren(copyFragment(next));
    selection.current = null;
  }

  useEffect(() => {
    if (value === lastValue.current) return;
    editor.current?.replaceChildren(copyFragment(value));
    lastValue.current = value;
    selection.current = null;
    history.current = [value]; historyIndex.current = 0;
  }, [value]);

  function emit() {
    if (disabled || !editor.current || composing.current) return;
    let next = readCopy(editor.current);
    if (!multiline) next = next.replace(/[\r\n]+/g, ' ');
    if (next.length > maxLength) {
      paint(lastValue.current ?? value); caretAtEnd();
      setLimitError(`${label} must be at most ${maxLength} characters.`); return;
    }
    setLimitError('');
    const expectedFields = Array.from(next.matchAll(/\{\{\s*(recipient_name|form_title)\s*\}\}/g)).length;
    if (expectedFields !== editor.current.querySelectorAll('[data-email-variable]').length
        || (!multiline && readCopy(editor.current) !== next)) {
      paint(next); caretAtEnd();
    }
    if (next !== lastValue.current) {
      history.current = [...history.current.slice(0, historyIndex.current + 1), next].slice(-100);
      historyIndex.current = history.current.length - 1;
      lastValue.current = next; onChange(next);
    }
    rememberSelection();
  }

  function activeRange() {
    const range = selection.current?.cloneRange();
    if (range && editor.current?.contains(range.commonAncestorContainer)) return range;
    const fallback = document.createRange(); fallback.selectNodeContents(editor.current!); fallback.collapse(false);
    return fallback;
  }

  function wholeFieldRange(range: Range) {
    const start = parentChip(range.startContainer), end = parentChip(range.endContainer);
    if (range.collapsed) {
      if (start) { range.setStartAfter(start); range.collapse(true); }
    } else {
      if (start) range.setStartBefore(start);
      if (end) range.setEndAfter(end);
    }
    return range;
  }

  function insert(text: string) {
    if (disabled || !editor.current) return;
    const next = multiline ? text.replace(/\r\n?/g, '\n') : text.replace(/[\r\n]+/g, ' ');
    const range = wholeFieldRange(activeRange());
    if (readCopy(editor.current).length - readCopy(range.cloneContents()).length + next.length > maxLength) {
      setLimitError(`${label} must be at most ${maxLength} characters.`); return;
    }
    editor.current.focus(); range.deleteContents();
    const fragment = copyFragment(next);
    const last = fragment.lastChild!;
    range.insertNode(fragment); range.setStartAfter(last); range.collapse(true);
    const selected = window.getSelection(); selected?.removeAllRanges(); selected?.addRange(range);
    emit();
  }

  function undo(direction: -1 | 1) {
    const index = historyIndex.current + direction;
    if (index < 0 || index >= history.current.length) return;
    const next = history.current[index]; historyIndex.current = index;
    lastValue.current = next; paint(next); caretAtEnd(); setLimitError(''); onChange(next);
  }

  return <div className="space-y-1.5">
    <span id={`${id}-label`} className="block text-xs font-semibold">{label}</span>
    <div ref={editor} role="textbox" aria-labelledby={`${id}-label`} aria-describedby={`${id}-help`}
      aria-multiline={multiline} aria-disabled={disabled} aria-invalid={Boolean(problem)}
      contentEditable={!disabled} suppressContentEditableWarning spellCheck
      tabIndex={disabled ? -1 : 0}
      className={`w-full whitespace-pre-wrap break-words rounded-lg border bg-white px-3 py-2 text-sm font-normal outline-none focus:ring-2 focus:ring-primary-200 ${multiline ? 'min-h-44' : 'min-h-10'} ${disabled ? 'opacity-50' : ''} ${problem ? 'border-red-400' : 'border-foreground-200'}`}
      onInput={emit} onMouseUp={rememberSelection} onKeyUp={rememberSelection} onBlur={rememberSelection}
      onCompositionStart={() => { composing.current = true; }}
      onCompositionEnd={() => { composing.current = false; emit(); }}
      onKeyDown={event => {
        if (disabled || composing.current) return;
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
          event.preventDefault(); undo(event.shiftKey ? 1 : -1);
        } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'y') {
          event.preventDefault(); undo(1);
        } else if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
          event.preventDefault(); rememberSelection(); if (multiline) insert('\n');
        } else if ((event.ctrlKey || event.metaKey) && ['b', 'i', 'u'].includes(event.key.toLowerCase())) {
          event.preventDefault(); // Email copy remains plain text with protected fields.
        }
      }}
      onPaste={event => { event.preventDefault(); rememberSelection(); insert(event.clipboardData.getData('text/plain')); }}
      onDrop={event => event.preventDefault()}
      onCopy={event => {
        rememberSelection(); const range = wholeFieldRange(activeRange());
        if (!range.collapsed) { event.preventDefault(); event.clipboardData.setData('text/plain', readCopy(range.cloneContents())); }
      }}
      onCut={event => {
        event.preventDefault(); if (disabled) return;
        rememberSelection(); const range = wholeFieldRange(activeRange());
        if (!range.collapsed) { event.clipboardData.setData('text/plain', readCopy(range.cloneContents())); selection.current = range; insert(''); }
      }} />
    <div role="group" aria-label={`Insert personalised field into ${label}`} className="flex flex-wrap gap-2">
      {variables.map(variable => <button key={variable.key} type="button" disabled={disabled}
        aria-label={`Insert ${variable.label.toLowerCase()} into ${label}`}
        onMouseDown={event => { event.preventDefault(); rememberSelection(); }}
        onClick={() => insert(tokenFor(variable))}
        className="rounded-md border border-primary-200 bg-white px-2 py-1 text-[11px] font-semibold text-primary-700 disabled:opacity-40">+ {variable.label}</button>)}
    </div>
    <p id={`${id}-help`} className={`text-xs ${problem ? 'text-red-700' : 'text-foreground-500'}`} role={problem ? 'alert' : undefined}>
      {problem || 'Personalised fields are filled automatically and can be removed as a whole.'}
    </p>
  </div>;
}
