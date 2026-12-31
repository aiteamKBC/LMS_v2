import { createContext, useContext } from 'react';
import type { useReferenceLearning } from './useReferenceLearning';

export const ReferenceLearningContext = createContext<ReturnType<typeof useReferenceLearning> | null>(null);
export function useReferenceStudio() {
  const context = useContext(ReferenceLearningContext);
  if (!context) throw new Error('Studio weekly workspace provider is missing.');
  return context;
}
