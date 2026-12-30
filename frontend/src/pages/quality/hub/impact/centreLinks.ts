import {
  BookMarked, Bookmark, ChartNoAxesColumn, FileSearch, FolderOpen, Landmark, MessageSquareQuote,
  Mic, Unplug, ScrollText, Settings, Shield, Sparkles, TrendingUp, Trophy, Users, Video,
  type LucideIcon,
} from 'lucide-react';
import { impactLink } from './impactData';

type Item = [key: string, title: string, icon: LucideIcon];
export const sections: { heading: string; items: Item[] }[] = [
  { heading: '', items: [['voices', 'KBC Voices · survey portal', MessageSquareQuote]] },
  { heading: 'Evidence', items: [
    ['overview', 'Overview', Landmark],
    ['withdrawal', 'Withdrawal', Users],
    ['framework', 'Framework', Shield],
    ['inspection', 'Inspection room', FileSearch],
    ['cases', 'Case library', BookMarked],
    ['inclusion', 'Inclusion dashboard', Users],
    ['inclusion-cases', 'Inclusion case studies', BookMarked],
    ['excellence', 'Evidence of excellence', Sparkles],
    ['bank', 'Evidence bank', ChartNoAxesColumn],
    ['videos', 'Video clips', Video],
  ] },
  { heading: 'Corpus', items: [
    ['feedback', 'Continuous feedback', MessageSquareQuote],
    ['policies', 'Policies', ScrollText],
    ['surveys', 'Surveys & voice', MessageSquareQuote],
    ['testimonials', 'Recorded testimonials', Mic],
    ['careers', 'Career advising evidence', BookMarked],
    ['video-library', 'Video clip library', Mic],
    ['sessions', 'Coaching & reviews', Mic],
    ['achievement', 'Achievement', Trophy],
    ['outlook', 'Achievement Outlook', TrendingUp],
    ['documents', 'Documents centre', FolderOpen],
  ] },
  { heading: 'Ofsted inclusion cases', items: [
    ['ofsted-cases', 'Eight inclusion case studies', FileSearch],
    ['ilp-audit', 'ILP Ofsted Audit', FileSearch],
  ] },
  { heading: 'Workspace', items: [
    ['reading', 'Reading list', Bookmark],
    ['sources', 'Data sources', Unplug],
  ] },
  { heading: 'Administration', items: [['admin', 'Admin & import', Settings]] },
];

const linked = ['overview', 'feedback', 'sessions'] as const;
const isLinked = (key: string): key is typeof linked[number] => linked.some(id => key === id);
const items = sections.flatMap(section => section.items);

export function pendingSection(page: string) {
  return items.find(([key]) => !isLinked(key) && page === 'centre-' + key);
}

export function centreLink(params: URLSearchParams, key: string) {
  if (isLinked(key)) return impactLink(params, key);
  const next = new URLSearchParams(impactLink(params, 'overview'));
  next.set('page', 'centre-' + key);
  return '?' + next;
}

export type Identity = { email: string; role: string };
