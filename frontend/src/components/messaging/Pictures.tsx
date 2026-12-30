import { useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, X } from 'lucide-react';
import type { ChatImage } from '@/api/messaging';
import styles from './Chat.module.css';

const control = `${styles.round} bg-black/60 text-white hover:bg-black/80`;

/** A message's pictures. Small copies here; the large one loads only when opened. */
export function Pictures({ images, sender, urlOf }: { images: ChatImage[]; sender: string; urlOf: (id: string, small?: boolean) => string }) {
  const [open, setOpen] = useState<number | null>(null);
  const [failed, setFailed] = useState<string[]>([]);
  const dialog = useRef<HTMLDialogElement>(null);
  const shown = open === null ? null : images[open];
  const label = (index: number) => `Picture ${images.length > 1 ? `${index + 1} of ${images.length} ` : ''}from ${sender}`;
  const isOpen = open !== null;
  useEffect(() => { if (isOpen) dialog.current?.showModal(); }, [isOpen]);

  const move = (step: number) => setOpen(current => (current === null ? null : (current + step + images.length) % images.length));

  return <>
    <div className={`${styles.pictures} ${images.length > 1 ? styles.several : ''}`}>
      {images.map((image, index) => (failed.includes(image.id)
        ? <p key={image.id} className="p-3 text-xs italic">This picture could not be loaded.</p>
        : <button key={image.id} type="button" aria-label={`Open ${label(index).toLowerCase()}`} onClick={() => setOpen(index)}
          style={images.length > 1 ? undefined : { aspectRatio: `${image.width} / ${image.height}` }}>
          <img src={urlOf(image.id, true)} alt="" loading="lazy" onError={() => setFailed(current => [...current, image.id])} />
        </button>))}
    </div>
    {shown && <dialog ref={dialog} aria-label={label(open!)} className={styles.viewer} onClose={() => setOpen(null)}
      onClick={event => { if (event.target === event.currentTarget) dialog.current?.close(); }}
      onKeyDown={event => { if (images.length > 1 && event.key === 'ArrowLeft') move(-1); if (images.length > 1 && event.key === 'ArrowRight') move(1); }}>
      <img key={shown.id} src={urlOf(shown.id)} alt={label(open!)} />
      <button type="button" autoFocus aria-label="Close picture" onClick={() => dialog.current?.close()} className={`${control} absolute right-3 top-3`}><X size={20} aria-hidden="true" /></button>
      {images.length > 1 && <>
        <button type="button" aria-label="Previous picture" onClick={() => move(-1)} className={`${control} absolute left-3 top-1/2`}><ChevronLeft size={22} aria-hidden="true" /></button>
        <button type="button" aria-label="Next picture" onClick={() => move(1)} className={`${control} absolute right-3 top-1/2`}><ChevronRight size={22} aria-hidden="true" /></button>
      </>}
    </dialog>}
  </>;
}

/** A picture still on this computer, before it is sent. */
export function LocalPicture({ file, className }: { file: File; className?: string }) {
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    const made = URL.createObjectURL(file);
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [file]);
  return <img src={url} alt={file.name} className={className} />;
}
