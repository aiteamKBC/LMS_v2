import { createContext } from 'react';

/** Presentation opt-in only; activity validation and submission remain canonical. */
export const ActivityDialogPresentation = createContext<'standard' | 'studio'>('standard');
