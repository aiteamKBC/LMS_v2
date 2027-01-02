import { Download, FileText } from 'lucide-react';
import type { ChatFile } from '@/api/messaging';
import styles from './Chat.module.css';

const sizeOf = (bytes: number) => (bytes < 1024 ** 2 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`);

/** A document in a message. It is downloaded, never opened inside the site. Without `url` it is one not sent yet. */
export function FileCard({ file, url }: { file: ChatFile; url?: string }) {
  const content = <>
    <FileText size={26} aria-hidden="true" className="shrink-0" />
    <span className="min-w-0 flex-1">
      <span dir="auto" className="line-clamp-2 font-medium [overflow-wrap:anywhere]">{file.name}</span>
      <span className="block text-xs opacity-80">{file.name.split('.').pop()?.toUpperCase()} · {sizeOf(file.size)}</span>
    </span>
    {url && <Download size={18} aria-hidden="true" className="shrink-0" />}
  </>;
  return url
    ? <a href={url} download={file.name} aria-label={`Download ${file.name}, ${sizeOf(file.size)}`} className={styles.file}>{content}</a>
    : <div className={styles.file}>{content}</div>;
}
