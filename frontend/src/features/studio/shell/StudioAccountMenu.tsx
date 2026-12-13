import { LogOut, PanelsTopLeft, UserRound } from 'lucide-react';
import { StudioHeaderPopover } from './StudioHeaderPopover';

export function StudioAccountMenu({ name, initials, onOpen, onSwitchToTab, onLogout }: {
  name: string; initials: string; onOpen: () => void; onSwitchToTab: () => void; onLogout: () => void;
}) {
  return <div className="relative shrink-0">
    <StudioHeaderPopover title="Your account" description={name} label="Open Studio account menu"
      icon={<UserRound size={20} aria-hidden="true" />} compact onOpen={onOpen}
      triggerContent={() => <span className="studio-account-avatar grid h-10 w-10 shrink-0 place-items-center rounded-full bg-primary text-sm font-bold text-primary-foreground">{initials}</span>}>
      {close => <div className="space-y-1 p-3">
        <button type="button" className="flex w-full items-center gap-3 rounded-lg px-3 py-3 text-left text-sm font-semibold hover:bg-sage focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
          onClick={() => { close(); onSwitchToTab(); }}><PanelsTopLeft size={18} aria-hidden="true" />Switch to Tab View</button>
        <button type="button" className="flex w-full items-center gap-3 rounded-lg px-3 py-3 text-left text-sm hover:bg-sage focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
          onClick={() => { close(); onLogout(); }}><LogOut size={18} aria-hidden="true" />Sign out</button>
      </div>}
    </StudioHeaderPopover>
  </div>;
}
