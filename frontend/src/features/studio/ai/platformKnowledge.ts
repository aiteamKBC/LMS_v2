import catalogue from './platformCapabilities.json';
import { isContentQuestion } from './contentQuestion';
import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { studentWeekId } from '@/api/weeklyLearning';
import type { WebPointPlan } from '@/api/webWeekPoints';
import { partitionHomeResources } from '../home/weeklyResources';
import { referenceActivity, isReadingRoomAudio } from '../lovable/model';
import { tutorConversationActivities, tutorConversationMapping } from '../lovable/tutorConversationMapping';
import { isStudioNavigationOnly } from '../week/presentation';
import type { AIAction } from './api';
import type { ResponseBlock } from './responseTypes';

export const platformCapabilities = catalogue;
export type PlatformReply = { text: string; actions: AIAction[]; platformFeatures: string[]; controls: string[]; screenGuidance?: boolean; blocks?: ResponseBlock[] };
const normalized = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
export function platformMatches(text: string): typeof catalogue {
  if (isContentQuestion(text)) return [];
  const intent = text.replace(/\bexplain\s+how(?=\s+(?:to\b|(?:do|can|should) i\b))/gi, 'how');
  if (/\bwhat (?:is|are)\b.+\b(?:in|from|according to)\b|\bwhat (?:does|do)\b.+\b(?:say|mean|teach|cover)\b/i.test(text)) return [];
  if (!/\b(how|where|access|open|use|find|play|start|navigate|help|what is|what are|can i|is|are|tell me|why|show|switch|change)\b/i.test(intent)
    || /\b(explain|summari[sz]e|compare|transcript|(?:quiz|assessment|correct|model)\s+answers?|solutions?|write my|do my|submit for me)\b/i.test(intent)) return [];
  const query = ` ${normalized(text)} `;
  const matches = catalogue.filter(f => f.aliases.some(alias => query.includes(` ${alias} `)));
  return matches.some(f => f.id === 'monthly-submission') ? matches.filter(f => f.id !== 'assignments') : matches;
}
export function platformControl(id: string): HTMLElement | null {
  const feature = catalogue.find(f => f.id === id);
  if (!feature) return null;
  const candidates = feature.selector ? [...document.querySelectorAll<HTMLElement>(feature.selector)]
    : [...document.querySelectorAll<HTMLElement>('button, a, [role="tab"]')].filter(node => feature.controls.some(label =>
      normalized(node.getAttribute('aria-label') || node.textContent || '') === normalized(label)));
  return candidates.find(node => !node.closest('.studio-ai-root, [hidden], [aria-hidden="true"]')
    && !node.matches(':disabled, [aria-disabled="true"]') && getComputedStyle(node).display !== 'none'
    && getComputedStyle(node).visibility !== 'hidden'
    && !Array.from(parents(node)).some(parent => getComputedStyle(parent).display === 'none')) ?? null;
}
function* parents(node: HTMLElement): Generator<HTMLElement> {
  for (let parent = node.parentElement; parent; parent = parent.parentElement) yield parent;
}
export function platformGuidance(text: string, week: CanonicalWeek | null, selected: CanonicalSelectedWeek | null,
  points: WebPointPlan | null, activeId?: string, previousFeatures: string[] = []): PlatformReply | null {
  let features = platformMatches(text);
  if (!features.length && /^(?:how (?:do|can) i (?:open|use|access) (?:it|that)|where is (?:it|that button))\??$/i.test(text.trim()))
    features = catalogue.filter(f => previousFeatures.includes(f.id));
  if (!features.length) return null;
  const rows = week && selected ? selected.activities.filter(a => !isStudioNavigationOnly(a)) : [];
  const all = rows.map(referenceActivity);
  const actions: AIAction[] = [], controls: string[] = [], paragraphs: string[] = [];
  const blocks: ResponseBlock[] = [];
  const partition = week && selected ? partitionHomeResources(week, selected, points) : null;
  for (const feature of features.slice(0, 3)) {
    let eligible = rows.filter(a => a.contentAvailable);
    if (feature.destination === 'conversation') {
      const readings = all.filter(a => a.type === 'reading' && a.canonical.contentAvailable);
      const active = rows.find(a => a.id === activeId);
      const scoped = activeId ? readings.filter(a => a.id === activeId || active?.sourceReadingComponentIds?.includes(a.id)
        || active?.additionalPointReadingRoomIds?.includes(a.id)) : readings;
      const verified = new Set<string>();
      for (const reading of scoped) {
        const group = partition && [...partition.groups, ...partition.caseStudies, { activities: partition.other }]
          .find(g => g.activities.some(a => a.id === reading.id));
        const members = group?.activities.map(referenceActivity) ?? all.filter(a => a.id === reading.id
          || a.canonical.sourceReadingComponentIds?.includes(reading.id));
        const room = partition?.editorial ? tutorConversationActivities(all, reading.id, members) : members;
        const mapping = tutorConversationMapping(room, reading.id);
        if ([...mapping.linked, ...mapping.additional].some(a => a.canonical.contentAvailable)) verified.add(reading.id);
      }
      eligible = eligible.filter(a => verified.has(a.id));
    } else if (feature.destination === 'reading') eligible = eligible.filter(a => referenceActivity(a).type === 'reading');
    else if (feature.destination === 'video') eligible = eligible.filter(a => referenceActivity(a).type === 'video');
    else if (feature.destination === 'podcast') eligible = eligible.filter(a => referenceActivity(a).type === 'podcast' && !isReadingRoomAudio(referenceActivity(a)));
    else if (feature.destination === 'quiz') eligible = eligible.filter(a => referenceActivity(a).type === 'quiz');
    else if (feature.destination === 'assignment') eligible = eligible.filter(a => a.type.toLowerCase().includes('assignment'));
    else eligible = [];
    if (activeId && feature.destination === 'reading') eligible = eligible.filter(a => a.id === activeId);
    const control = (week || feature.id === 'module-week-navigation') && platformControl(feature.id);
    if (control) controls.push(feature.id);
    if (week) for (const a of eligible.slice(0, 4)) {
      const action: AIAction = { kind: 'activity', moduleId: week.moduleId, weekId: studentWeekId(week), componentId: a.id,
        label: `${feature.destination === 'conversation' ? 'Open related Reading Room' : 'Open'}: ${a.title}` };
      if (!actions.some(other => other.componentId === action.componentId) && actions.length < 4) actions.push(action);
    }
    const state = feature.destination === 'conversation'
      ? eligible.length ? 'Selected context: a verified assigned recording is linked to the Reading Room offered below.'
        : 'Selected context: no available recording with a verified Reading Room relationship was found here. The Tutor Conversation feature still exists; no unrelated activity has been substituted.'
      : eligible.length ? 'Selected context: the destinations below are assigned in the current projection; access is checked again when opened.'
        : control ? 'Selected context: the existing control is visible. Showing it does not activate it or confirm eligibility.'
          : 'Selected context: no direct destination is verified on this screen. These are general platform instructions, not a claim that this learner has access.';
    paragraphs.push(`${feature.title}\n${feature.purpose}\nLocation: ${feature.location}\n${feature.steps.map((step, i) => `${i+1}. ${step}`).join('\n')}\nAvailability: ${feature.availability}\n${state}`);
    blocks.push({ kind: 'markdown', text: feature.purpose }, { kind: 'steps', title: feature.title, steps: feature.steps,
      note: `Location: ${feature.location}\nAvailability: ${feature.availability}\n${state}` });
  }
  return { text: paragraphs.join('\n\n'), blocks, actions, platformFeatures: features.slice(0, 3).map(f => f.id), controls };
}
