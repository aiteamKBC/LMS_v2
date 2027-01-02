import { useEffect, useRef, useState } from 'react';
import { Smile } from 'lucide-react';
import styles from './Chat.module.css';

const EMOJI = '😀 😂 😊 😍 😉 😎 🤔 😅 🙂 😢 😭 😮 😴 🤗 🥳 😇 👍 👎 👏 🙏 💪 👋 🤝 ✌️ ❤️ 💜 🔥 ⭐ 🎉 ✅ ❌ ❓ 💡 📌 📚 📝 📅 ⏰ ☕ 🎓'.split(' ');

export function EmojiButton({ disabled, onPick }: { disabled: boolean; onPick: (emoji: string) => void }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  return (
    <div ref={root} className="relative" onKeyDown={event => { if (event.key === 'Escape') setOpen(false); }}>
      <button type="button" disabled={disabled} aria-label="Emoji" aria-expanded={open} onClick={() => setOpen(!open)} className={`${styles.round} text-foreground-600 hover:bg-primary-50`}><Smile size={22} aria-hidden="true" /></button>
      {open && <div role="group" aria-label="Choose an emoji" className="absolute bottom-full left-0 z-20 mb-2 grid w-max grid-cols-8 rounded-2xl border border-[var(--kbc-border)] bg-[var(--kbc-surface)] p-2">
        {EMOJI.map(emoji => <button key={emoji} type="button" aria-label={emoji} onClick={() => { onPick(emoji); setOpen(false); }} className={styles.emoji}>{emoji}</button>)}
      </div>}
    </div>
  );
}
