import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import { FloatingMenu } from '@/components/ui/FloatingMenu';
import styles from './Chat.module.css';

export interface ChatAction { label: string; icon: LucideIcon; onChoose: () => void; danger?: boolean; disabled?: boolean }

/** One button with everything that can be done to a conversation or a message. */
export function ChatMenu({ label, trigger, triggerClassName, actions }: { label: string; trigger: ReactNode; triggerClassName: string; actions: ChatAction[] }) {
  return <FloatingMenu label={label} panelLabel={label} trigger={trigger} triggerClassName={triggerClassName}>{close => actions.map(({ label: name, icon: Icon, onChoose, danger, disabled }) =>
    // What was chosen decides where the focus goes next.
    <button key={name} type="button" disabled={disabled} onClick={() => { close({ restoreFocus: false }); onChoose(); }} className={`${styles.action} ${danger ? styles.danger : ''}`}>
      <Icon size={16} aria-hidden="true" />{name}</button>)}</FloatingMenu>;
}
