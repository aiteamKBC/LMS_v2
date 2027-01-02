import { useState } from 'react';
import { Users } from 'lucide-react';
import { photoUrl } from '@/api/messaging';
import styles from './Chat.module.css';
import { toneOf } from './tones';

const initials = (name: string) => {
  const words = name.trim().split(/\s+/);
  return [words[0], words.length > 1 ? words[words.length - 1] : ''].map(word => [...word][0] ?? '').join('').toUpperCase();
};

/** The photo, or initials when there is none or it has since been removed. */
export function Avatar({ name, photo, group = false, small = false }: { name: string; photo?: string | null; group?: boolean; small?: boolean }) {
  const [failed, setFailed] = useState<string | null>(null);
  return <span aria-hidden="true" className={`${styles.avatar} ${small ? styles.small : ''} ${toneOf(name)}`}>
    {photo && photo !== failed ? <img src={photoUrl(photo)} alt="" loading="lazy" onError={() => setFailed(photo)} />
      : group ? <Users size={small ? 14 : 19} /> : initials(name)}</span>;
}
