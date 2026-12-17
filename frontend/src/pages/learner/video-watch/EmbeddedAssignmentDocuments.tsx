import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import DOMPurify from 'dompurify';
import { embeddedReadingPdfs } from './embeddedReadingPdf';
import { InlineAttachmentPreview } from './page';

/** Replace only recognised PDF embeds. Retain assignment sanitisation and the
 * authored position, and keep viewer instances stable across timer ticks. */
export function EmbeddedAssignmentDocuments({ value, scope, className }: { value: string; scope: string; className?: string }) {
  const content = useMemo(() => {
    const parsed = embeddedReadingPdfs(value, true);
    return { ...parsed, markup: { __html: DOMPurify.sanitize(parsed.html) } };
  }, [value]);
  const root = useRef<HTMLDivElement>(null);
  const [slots, setSlots] = useState<HTMLElement[]>([]);
  useLayoutEffect(() => {
    setSlots([...root.current?.querySelectorAll<HTMLElement>('[data-embedded-pdf]') || []]);
  }, [content]);
  return <>
    <div ref={root} className={className} dangerouslySetInnerHTML={content.markup} />
    {slots.map((slot, index) => {
      const document = content.documents.find(file => file.url === slot.dataset.embeddedPdf);
      return document ? createPortal(<InlineAttachmentPreview url={document.url} title={document.title}
        annotationKey={`${scope}:${document.url}`} versionedAnnotations allowAnnotatedDownload />, slot, `${document.url}:${index}`) : null;
    })}
  </>;
}
