import styles from './Chat.module.css';

const TONES = [styles.c0, styles.c1, styles.c2, styles.c3, styles.c4, styles.c5];

/** The same colour every time for one name. */
export const toneOf = (name: string) => TONES[[...name].reduce((sum, letter) => (sum * 31 + letter.codePointAt(0)!) >>> 0, 7) % TONES.length];
