import type { Reaction } from '@/api/messaging';
import { FloatingMenu } from '@/components/ui/FloatingMenu';
import styles from './Chat.module.css';

/** The same ones as the server allows. */
const CHOICES: [string, string][] = [['👍', 'Like'], ['❤️', 'Love'], ['😂', 'Laugh'], ['😮', 'Surprised'], ['😢', 'Sad'], ['🙏', 'Thanks']];
const nameOf = (emoji: string) => CHOICES.find(([value]) => value === emoji)?.[1] ?? emoji;

/** The choices at the top of a message's menu. Choosing one's own again takes it back. */
export function ReactionChoices({ chosen, onChoose }: { chosen: string | undefined; onChoose: (emoji: string | null) => void }) {
  return <div role="group" aria-label="React" className={styles.choices}>
    {CHOICES.map(([emoji, name]) => <button key={emoji} type="button" aria-label={name} title={name} aria-pressed={emoji === chosen}
      onClick={() => onChoose(emoji === chosen ? null : emoji)} className={styles.emoji}>{emoji}</button>)}
  </div>;
}

/** Under a message: what people chose. Opens to show who, and to take one's own back. */
export function Reactions({ reactions, onRemove }: { reactions: Reaction[]; onRemove: () => void }) {
  const total = reactions.reduce((sum, { count }) => sum + count, 0);
  return <FloatingMenu panelLabel="Reactions" triggerClassName={`${styles.reactions} text-foreground-700`}
    label={`Reactions: ${reactions.map(({ emoji, count }) => `${nameOf(emoji)} ${count}`).join(', ')}`}
    trigger={<><span aria-hidden="true">{reactions.slice(0, 3).map(({ emoji }) => emoji).join('')}</span>{total > 1 && <span>{total}</span>}</>}>
    {close => <div className={styles.who}>
      <ul>{reactions.flatMap(({ emoji, mine, names }) => [...(mine ? ['You'] : []), ...names].map((name, index) => <li key={`${emoji}${index}`}>
        <span dir="auto" className="min-w-0 flex-1 truncate">{name}</span><span aria-hidden="true">{emoji}</span><span className="sr-only">{nameOf(emoji)}</span></li>))}</ul>
      {reactions.some(({ mine }) => mine) && <button type="button" onClick={() => { close({ restoreFocus: false }); onRemove(); }} className={`${styles.action} w-full`}>Remove my reaction</button>}
    </div>}
  </FloatingMenu>;
}
