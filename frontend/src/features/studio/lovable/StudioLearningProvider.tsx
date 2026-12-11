import type { ReactNode } from 'react';
import { useReferenceLearning } from './useReferenceLearning';
import { ReferenceLearningContext } from './context';

/** One authorized account scope, retained above every Studio route. */
export function StudioLearningProvider({ children }: { children: ReactNode }) {
  const learning = useReferenceLearning();
  return <ReferenceLearningContext.Provider value={learning}>{children}</ReferenceLearningContext.Provider>;
}
