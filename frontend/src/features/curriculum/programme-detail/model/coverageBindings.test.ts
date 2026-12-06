import { describe, expect, it } from 'vitest';
import { buildHeatmapModuleBindings } from './coverageBindings';

const coverageModule = (id: string, name: string) => ({
  module_id: id, moduleId: id, module_name: name, moduleName: name,
});

describe('coverage module identity and display keys', () => {
  it('keeps real suffixed titles separate from duplicate-title labels', () => {
    const modules = [
      coverageModule('M1', 'X'), coverageModule('M2', 'X'),
      coverageModule('M3', 'X (2)'), coverageModule('M4', 'X (3)'),
      coverageModule('M5', 'X (2)'),
    ];
    const bindings = buildHeatmapModuleBindings(modules);
    expect(bindings.map(binding => binding.label)).toEqual(['X', 'X (4)', 'X (2)', 'X (3)', 'X (2) (2)']);
    // Coverage uses these labels as object keys: no column may overwrite another.
    const columns = Object.fromEntries(bindings.map(binding => [binding.label, binding.backendIndex]));
    expect(Object.values(columns)).toEqual([0, 1, 2, 3, 4]);
  });

  it('reserves titles of unmatched backend modules before naming programme duplicates', () => {
    const bindings = buildHeatmapModuleBindings([
      coverageModule('M3', 'X (2)'), coverageModule('M2', 'X'), coverageModule('M1', 'X'),
    ], [{ id: 'M1', name: 'X' }, { id: 'M2', name: 'X' }]);
    expect(bindings).toEqual([
      { label: 'X', backendIndex: 2 },
      { label: 'X (3)', backendIndex: 1 },
      { label: 'X (2)', backendIndex: 0 },
    ]);
  });

  it('matches trimmed IDs without collapsing punctuation or case', () => {
    const bindings = buildHeatmapModuleBindings([
      coverageModule('MODA', 'Unpunctuated'),
      coverageModule('mod-a', 'Lowercase'),
      coverageModule(' MOD-A ', 'Hyphenated'),
    ], [
      { id: 'delivery-a', moduleCatalogueId: ' MOD-A ', name: 'Hyphenated' },
      { id: 'MODA', name: 'Unpunctuated' },
      { id: 'mod-a', name: 'Lowercase' },
    ]);
    expect(bindings.map(binding => binding.backendIndex)).toEqual([2, 0, 1]);
  });

  it('does not discard distinct aliases because their punctuation normalizes alike', () => {
    const bindings = buildHeatmapModuleBindings([coverageModule('MOD-A', 'Canonical')], [
      { id: 'delivery-a', moduleCatalogueId: 'MODA', catalogueId: 'MOD-A', name: 'Canonical' },
    ]);
    expect(bindings).toEqual([{ label: 'Canonical', backendIndex: 0 }]);
  });
});
