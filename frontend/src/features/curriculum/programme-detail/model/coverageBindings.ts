import type { CurriculumKsbCoverageResponse } from '@/lib/curriculumApi';
import type { Module } from './types';
import { clean } from './presentation';

export type CoverageProgrammeModule = Pick<Module, 'id' | 'name' | 'moduleCatalogueId' | 'catalogueId' | 'moduleId' | 'structureId'>;

type HeatmapModuleBinding = { label: string; backendIndex?: number };

function uniqueModuleLabels(bindings: HeatmapModuleBinding[]): HeatmapModuleBinding[] {
  // Reserve real titles first: a generated "X (2)" must not take the key of
  // another module actually named "X (2)" later in the list.
  const reserved = new Set(bindings.map(binding => clean(binding.label, 'Module')));
  const used = new Set<string>();
  const nextSuffix = new Map<string, number>();
  return bindings.map(binding => {
    const baseName = clean(binding.label, 'Module');
    let label = baseName;
    if (used.has(label)) {
      let suffix = nextSuffix.get(baseName) || 2;
      do {
        label = `${baseName} (${suffix++})`;
      } while (used.has(label) || reserved.has(label));
      nextSuffix.set(baseName, suffix);
    }
    used.add(label);
    return { ...binding, label };
  });
}

function identifierKeys(values: unknown[]) {
  return [...new Set(values.map(value => clean(value)).filter(Boolean))];
}

export function buildHeatmapModuleBindings(
  coverageModules: CurriculumKsbCoverageResponse['heatmap']['modules'],
  programmeModules: CoverageProgrammeModule[] = [],
): HeatmapModuleBinding[] {
  const backendModules = coverageModules.map((module, index) => ({
    index,
    label: clean(module.module_name || module.moduleName, `Module ${index + 1}`),
    keys: identifierKeys([
      module.module_id,
      module.moduleId,
    ]),
  }));
  const usedBackendIndexes = new Set<number>();

  if (!programmeModules.length) {
    return uniqueModuleLabels(backendModules.map(module => ({
      label: module.label,
      backendIndex: module.index,
    })));
  }

  const bindings = programmeModules.map((programmeModule, index) => {
    const programmeKeys = identifierKeys([programmeModule.moduleCatalogueId, programmeModule.catalogueId, programmeModule.moduleId, programmeModule.structureId, programmeModule.id]);
    const backendModule = backendModules.find(module => (
      !usedBackendIndexes.has(module.index) &&
      module.keys.some(key => programmeKeys.includes(key))
    ));
    if (backendModule) usedBackendIndexes.add(backendModule.index);
    return {
      label: programmeModule.name || backendModule?.label || `Module ${index + 1}`,
      backendIndex: backendModule?.index,
    };
  });

  backendModules.forEach(module => {
    if (usedBackendIndexes.has(module.index)) return;
    bindings.push({
      label: module.label,
      backendIndex: module.index,
    });
  });
  return uniqueModuleLabels(bindings);
}
