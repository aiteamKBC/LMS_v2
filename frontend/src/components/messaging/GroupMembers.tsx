import { useCallback, useEffect, useState } from 'react';
import { GraduationCap, MessageSquare, User } from 'lucide-react';
import { fetchGroupMembers, type GroupMember } from '@/api/messaging';

const row = 'flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-sm text-foreground-900';

/** Who is in the group. Choosing somebody this person can write to opens their private conversation. */
export function GroupMembers({ groupId, canOpen, onOpen }: { groupId: string; canOpen: (key: string) => boolean; onOpen: (key: string) => void }) {
  const [members, setMembers] = useState<GroupMember[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setMembers(await fetchGroupMembers(groupId));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Please try again.');
    }
  }, [groupId]);
  useEffect(() => { void load(); }, [load]);

  return (
    <div className="max-h-64 shrink-0 overflow-y-auto border-b border-[var(--kbc-border)] px-3 py-2">
      {error && <p role="alert" className="p-2 text-sm text-foreground-700">Members could not be loaded. {error}{' '}
        <button type="button" onClick={() => void load()} className="font-semibold text-primary-700 underline">Try again</button></p>}
      {!members && !error && <p role="status" className="p-2 text-sm text-foreground-500">Loading members…</p>}
      {members && <ul aria-label="Group members" className="grid gap-x-3 sm:grid-cols-2">
        {members.map(member => {
          // A learner's only coach conversation is with their own coach, already in the list.
          const key = `learner:${member.id}`;
          const Icon = member.role === 'coach' ? GraduationCap : User;
          const content = <>
            <Icon size={16} aria-hidden="true" className="shrink-0 text-primary-700" />
            <span dir="auto" className="min-w-0 flex-1 truncate">{member.name}</span>
            {(member.isMe || member.role === 'coach') && <span className="shrink-0 text-xs text-foreground-500">{member.role === 'coach' ? 'Coach' : ''}{member.isMe && member.role === 'coach' ? ' · ' : ''}{member.isMe ? 'You' : ''}</span>}
          </>;
          return <li key={`${member.role}:${member.id}`}>
            {member.role === 'learner' && !member.isMe && canOpen(key)
              ? <button type="button" onClick={() => onOpen(key)} title={`Message ${member.name}`} className={`${row} hover:bg-primary-50`}>{content}<MessageSquare size={14} aria-hidden="true" className="shrink-0 text-foreground-500" /></button>
              : <div className={row}>{content}</div>}
          </li>;
        })}
      </ul>}
    </div>
  );
}
