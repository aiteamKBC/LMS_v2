import { createContext, useContext } from 'react';
import type { LearnerCalendarResponse } from '@/api/learnerCalendar';
import type { StudioMeeting, StudioMeetingKind } from './model';

export interface StudioCoachingContextValue {
  calendar: LearnerCalendarResponse | null;
  all: StudioMeeting[];
  current: Partial<Record<StudioMeetingKind, StudioMeeting>>;
  loading: boolean;
  errors: string[];
  preview: boolean;
  basePath: string;
  requestLoad: () => void;
  refresh: () => void;
  open: (key: string, booking?: boolean) => void;
}
export const StudioCoachingContext = createContext<StudioCoachingContextValue | null>(null);
export const useStudioCoaching = () => useContext(StudioCoachingContext);
