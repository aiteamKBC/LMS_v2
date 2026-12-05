import { type CurriculumStandard } from '@/lib/curriculumApi';
import {
  type KsbOption,
  type KsbMapping,
} from '@/pages/curriculum/module-builder/moduleAuthoringData';
import { normaliseDeepLinkValue } from '@/features/curriculum/module-authoring/model/draftTransforms';


export function standardToKsbOptions(standard: CurriculumStandard): KsbOption[] {
  return (standard.ksbs || []).map(ksb => ({
    id: `${standard.id}-${ksb.id || ksb.code}`,
    code: ksb.code,
    description: ksb.description,
    type: ksb.type,
    title: ksb.code,
    sourceType: 'standard',
    sourceId: ksbStandardSourceId(standard),
  }));
}


export function ksbStandardSourceId(standard: CurriculumStandard) {
  return `standard:${standard.id}`;
}


export function ksbSourceIdAliases(value?: string) {
  const raw = String(value || '').trim();
  const cleaned = cleanKsbSourceId(raw);
  const aliases = new Set<string>();
  [raw, cleaned].forEach(source => {
    const id = String(source || '').trim();
    if (!id) return;
    aliases.add(id);
    aliases.add(id.replace(/^profile:/, ''));
    if (!id.startsWith('standard:')) aliases.add(`profile:${id.replace(/^profile:/, '')}`);
    if (/^ksb-\d+$/i.test(id)) aliases.add(id.replace(/^ksb-/i, ''));
    if (/^\d+$/.test(id)) {
      aliases.add(`ksb-${id}`);
      aliases.add(`KSBP-${id}`);
      aliases.add(`profile:KSBP-${id}`);
    }
  });
  return Array.from(aliases).filter(Boolean);
}


export function ksbSourceIdsMatch(left?: string, right?: string) {
  const leftAliases = ksbSourceIdAliases(left).map(normaliseDeepLinkValue).filter(Boolean);
  const rightAliases = new Set(ksbSourceIdAliases(right).map(normaliseDeepLinkValue).filter(Boolean));
  return leftAliases.some(alias => rightAliases.has(alias));
}


export function cleanKsbSourceId(value?: string) {
  const text = String(value || '').trim();
  if (!text) return '';
  if (text.startsWith('profile:')) return text.replace(/^profile:/, '');
  return text;
}


// Every KSB source is an apprenticeship standard: KSB profiles
// (curriculum.ksb_profiles) no longer exist.
export function ksbMapSourceOptions(standards: CurriculumStandard[]): KsbSourceOption[] {
  return standards.map(standard => {
    const options = standardToKsbOptions(standard);
    const name = `${standard.code || standard.standardRef || standard.id} - ${standard.name}`;
    return {
      id: ksbStandardSourceId(standard),
      label: `Standard: ${name} - ${options.length || standard.total} KSBs`,
      title: standard.name || standard.code || 'Standard',
      subtitle: standard.code || standard.standardRef || '',
      options,
    };
  });
}


export function ksbSourceLabelMap(standards: CurriculumStandard[]) {
  const labels: Record<string, string> = {};
  standards.forEach(standard => {
    const label = `Skills standard: ${standard.code || standard.standardRef || standard.id} - ${standard.name}`;
    labels[ksbStandardSourceId(standard)] = label;
    labels[String(standard.id || '').trim()] = label;
  });
  return labels;
}


export function ksbSourceLabel(mapping: KsbMapping, sourceLabels: Record<string, string> = {}, fallbackProgrammeName = '') {
  const sourceId = String(mapping.sourceId || '').trim();
  if (sourceId && sourceLabels[sourceId]) return sourceLabels[sourceId];
  if (sourceId && sourceLabels[`profile:${sourceId}`]) return sourceLabels[`profile:${sourceId}`];
  const programmeLabel = sourceLabels[`programme:${normaliseDeepLinkValue(fallbackProgrammeName)}`];
  if (programmeLabel && /^ksb-\d+$/i.test(sourceId)) return programmeLabel;
  const sourceType = String(mapping.sourceType || '').trim().toLowerCase();
  if (sourceId && sourceId.startsWith('profile:')) return `KSB profile: ${sourceId.replace(/^profile:/, '')}`;
  if (sourceId && sourceId.startsWith('standard:')) return `Skills standard: ${sourceId.replace(/^standard:/, '')}`;
  if (sourceType === 'framework') return sourceId ? `KSB profile: ${sourceId}` : 'KSB profile';
  if (sourceType === 'standard') return sourceId ? `Skills standard: ${sourceId}` : 'Skills standard';
  return 'No source';
}


export function conciseKsbSourceLabel(label: string) {
  const text = String(label || '').trim();
  if (!text || text === 'No source') return 'No source';
  return text
    .replace(/^KSB profile:\s*/i, 'Profile - ')
    .replace(/^Skills standard:\s*/i, 'Standard - ');
}


export type KsbSourceOption = {
  id: string;
  label: string;
  title: string;
  subtitle: string;
  options: KsbOption[];
};
