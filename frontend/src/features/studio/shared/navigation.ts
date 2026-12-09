import {
  Bell,
  Bot,
  CalendarDays,
  ClipboardList,
  FileText,
  Home,
  type LucideIcon,
} from 'lucide-react';

export interface StudioNavigationItem {
  id: string;
  label: string;
  to: string;
  icon: LucideIcon;
}

export const STUDIO_NAVIGATION: readonly StudioNavigationItem[] = [
  { id: 'home', label: 'Home', to: '/studio', icon: Home },
  { id: 'calendar', label: 'Calendar', to: '/studio/calendar', icon: CalendarDays },
  { id: 'reminders', label: 'Reminders', to: '/studio/reminders', icon: Bell },
  { id: 'learning-assistant', label: 'Learning Assistant', to: '/studio/learning-assistant', icon: Bot },
  { id: 'learning-record', label: 'Learning Record', to: '/studio/learning-record', icon: FileText },
  { id: 'assignments', label: 'Assignments', to: '/studio/assignments', icon: ClipboardList },
] as const;

export function studioPageForPath(pathname: string): StudioNavigationItem {
  if (/^\/studio\/week\/[^/]+\/[^/]+\/point\/[^/]+/.test(pathname)) {
    return { ...STUDIO_NAVIGATION[0], id: 'point', label: 'Point Overview', to: '/studio/week' };
  }
  if (pathname.startsWith('/studio/week/')) {
    return { ...STUDIO_NAVIGATION[0], id: 'week', label: 'Week Overview', to: '/studio/week' };
  }
  return STUDIO_NAVIGATION.find(item => item.to !== '/studio' && pathname.startsWith(item.to))
    ?? STUDIO_NAVIGATION[0];
}
