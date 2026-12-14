import { createContext, useContext } from 'react';
import type { LearnerMetrics } from '@/api/learnerMetrics';
import type { StudioReminder } from './model';

export interface ReminderContext {
  items: StudioReminder[];
  metrics: LearnerMetrics | null;
  loading: boolean;
  errors: string[];
  refresh: () => void;
  requestLoad: () => void;
  preview: boolean;
  basePath: string;
  unread: number;
  markRead: () => void;
}
export const StudioReminderContext = createContext<ReminderContext | null>(null);
export const useStudioReminders = () => useContext(StudioReminderContext);
