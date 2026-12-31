import { createContext, useContext } from 'react';

export const StudioEligibilityContext = createContext<string | null>(null);
export const useStudioModuleId = () => useContext(StudioEligibilityContext);
