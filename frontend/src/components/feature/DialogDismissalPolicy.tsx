import { createContext, useContext } from 'react';

/** Opt-in for Studio; shared dialogs keep their existing Tab View defaults. */
export const ExplicitDialogDismissal = createContext(false);
export const useExplicitDialogDismissal = () => useContext(ExplicitDialogDismissal);
