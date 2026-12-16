export interface ModuleActivityDates {
  startDate: string;
  endDate: string;
}

/** Inclusive saved delivery dates, compared using the LMS business day. */
export function moduleActiveOn<T extends ModuleActivityDates>(activity: T | undefined, today: string) {
  return Boolean(activity?.startDate && activity.endDate
    && activity.startDate <= today && today <= activity.endDate);
}
