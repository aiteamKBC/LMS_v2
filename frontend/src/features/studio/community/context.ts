import { createContext, useContext, type Dispatch, type SetStateAction } from 'react';

export type CommunityTab = 'home' | 'group' | 'members' | 'private' | 'profile';
export interface CommunityState {
  tab: CommunityTab; selected: string | null; drafts: Record<string, { body: string; nonce: string }>;
  placement: string | null;
}
export const emptyCommunityState: CommunityState = { tab: 'home', selected: null, drafts: {}, placement: null };
export const CommunityContext = createContext<{ state: CommunityState; setState: Dispatch<SetStateAction<CommunityState>> } | null>(null);
export function useCommunityState() {
  const value = useContext(CommunityContext);
  if (!value) throw new Error('Community requires its Studio provider.');
  return value;
}
