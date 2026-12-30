import { Users } from 'lucide-react';
import styles from './Chat.module.css';
import { toneOf } from './tones';

const initials = (name: string) => {
  const words = name.trim().split(/\s+/);
  return [words[0], words.length > 1 ? words[words.length - 1] : ''].map(word => [...word][0] ?? '').join('').toUpperCase();
};

export function Avatar({ name, group = false, small = false }: { name: string; group?: boolean; small?: boolean }) {
  return <span aria-hidden="true" className={`${styles.avatar} ${small ? styles.small : ''} ${toneOf(name)}`}>{group ? <Users size={small ? 14 : 19} /> : initials(name)}</span>;
}
