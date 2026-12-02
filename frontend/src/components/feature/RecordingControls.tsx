import { createContext, useContext, type ComponentProps, type ReactNode } from 'react';
import { Link } from 'react-router-dom';

type Variant = 'secondary' | 'primary' | 'banner' | 'icon' | 'banner-icon' | 'danger' | 'danger-icon' | 'warning' | 'success' | 'rating' | 'surface';
const RecordingControlsContext = createContext(false);

/** Portals inherit this scope; shared controls keep their original style elsewhere. */
export function RecordingControlsProvider({ children }: { children: ReactNode }) {
  return <RecordingControlsContext.Provider value={true}>{children}</RecordingControlsContext.Provider>;
}

export function RecordingButton({ variant = 'secondary', ...props }: ComponentProps<'button'> & { variant?: Variant }) {
  const enabled = useContext(RecordingControlsContext);
  return <button {...props} data-recording-button={enabled ? variant : undefined} />;
}

export function RecordingLink({ variant = 'secondary', ...props }: ComponentProps<typeof Link> & { variant?: Variant }) {
  const enabled = useContext(RecordingControlsContext);
  return <Link {...props} data-recording-button={enabled ? variant : undefined} />;
}

export function RecordingAnchor({ variant = 'secondary', ...props }: ComponentProps<'a'> & { variant?: Variant }) {
  const enabled = useContext(RecordingControlsContext);
  return <a {...props} data-recording-button={enabled ? variant : undefined} />;
}
