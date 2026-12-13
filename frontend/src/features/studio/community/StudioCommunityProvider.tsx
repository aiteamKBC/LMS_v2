import { useState, type ReactNode } from 'react';
import { useAuth } from '@/hooks/useAuth';
import { CommunityContext, emptyCommunityState } from './context';

export function StudioCommunityProvider({ children }: { children: ReactNode }) {
  const { auth } = useAuth();
  return <AccountCommunity key={`${auth.account?.id ?? 'signed-out'}:${auth.account?.role}`} >{children}</AccountCommunity>;
}
function AccountCommunity({ children }: { children: ReactNode }) {
  const [state, setState] = useState(emptyCommunityState);
  return <CommunityContext.Provider value={{ state, setState }}>{children}</CommunityContext.Provider>;
}
