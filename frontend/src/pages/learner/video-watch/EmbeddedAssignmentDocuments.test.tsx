import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { AssignmentRichText } from './AssignmentBriefSections';
const preview = vi.hoisted(() => vi.fn());
vi.mock('./page', () => ({ InlineAttachmentPreview: (props: { url: string; title: string }) => {
  preview(props); return <div data-testid="pdf">{props.title}</div>;
} }));
afterEach(() => { cleanup(); preview.mockClear(); });

it('keeps an assignment PDF in its authored position, sanitises HTML and retains its viewer across timer renders', () => {
  const url = '/curriculum_api/curriculum/uploads/assignment/brief.pdf';
  const value = `<article><p>Before the brief</p><iframe title="Assignment brief" src="https://lms.kentbusinesscollege.org${url}"></iframe><p onclick="alert(1)">After the brief</p><script>alert(1)</script></article>`;
  const view = render(<AssignmentRichText value={value} documentScope="ACTIVITY:TOPIC" />);
  const pdf = screen.getByTestId('pdf');
  expect(screen.getByText('Before the brief').compareDocumentPosition(pdf) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(pdf.compareDocumentPosition(screen.getByText('After the brief')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(document.querySelector('iframe,script,[onclick]')).toBeNull();
  expect(preview).toHaveBeenLastCalledWith(expect.objectContaining({ url, annotationKey: `ACTIVITY:TOPIC:${url}`, versionedAnnotations: true }));
  view.rerender(<AssignmentRichText value={value} documentScope="ACTIVITY:TOPIC" />);
  expect(screen.getByTestId('pdf')).toBe(pdf);
});

it('leaves ordinary Tab View assignment rich text and plain text unchanged', () => {
  const view = render(<AssignmentRichText value="Plain instructions" />);
  expect(screen.getByText('Plain instructions').tagName).toBe('P');
  view.rerender(<AssignmentRichText value="<p>Rich <strong>instructions</strong></p>" />);
  expect(screen.getByText('instructions').tagName).toBe('STRONG');
  expect(preview).not.toHaveBeenCalled();
});
