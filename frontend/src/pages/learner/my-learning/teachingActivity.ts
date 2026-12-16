import type { ModuleActivityDates } from '@/lib/moduleActivity';

export type TeachingActivity = ModuleActivityDates & { lastLiveDate: string };
export type TeachingActivities = Record<string, TeachingActivity>;

export { moduleActiveOn as moduleTeachingActive } from '@/lib/moduleActivity';
