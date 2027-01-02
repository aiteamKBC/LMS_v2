import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import { FloatingMenu } from '@/components/ui/FloatingMenu';
import styles from './Chat.module.css';

export interface ChatAction { label: string; icon: LucideIcon; onChoose: () => void; danger?: boolean; disabled?: boolean }

/** One button with everything that can be done to a conversation or a message. A function is asked again each time it opens. `top` is given a way to close the menu. */
export function ChatMenu({ label, trigger, triggerClassName, actions, top }: { label: string; trigger: ReactNode; triggerClassName: string; actions: ChatAction[] | (() => ChatAction[]); top?: (close: () => void) => ReactNode }) {
  return <FloatingMenu label={label} panelLabel={label} trigger={trigger} triggerClassName={triggerClassName}>{close => <>{top?.(() => close({ restoreFocus: false }))}{(typeof actions === 'function' ? actions() : actions).map(({ label: name, icon: Icon, onChoose, danger, disabled }) =>
    // What was chosen decides where the focus goes next.
    <button key={name} type="button" disabled={disabled} onClick={() => { close({ restoreFocus: false }); onChoose(); }} className={`${styles.action} ${danger ? styles.danger : ''}`}>
      <Icon size={16} aria-hidden="true" />{name}</button>)}</>}</FloatingMenu>;
}
