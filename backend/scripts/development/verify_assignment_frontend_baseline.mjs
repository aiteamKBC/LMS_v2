// Compare unchanged tests against committed source without altering the checkout.
import { execFileSync } from 'node:child_process';
import { resolve, relative } from 'node:path';
import { pathToFileURL } from 'node:url';
import { writeFileSync } from 'node:fs';

const root = process.cwd();
const output = resolve(process.argv[2]);
const { startVitest } = await import(pathToFileURL(resolve(root, 'frontend/node_modules/vitest/dist/node.js')));
const revision = execFileSync('git', ['rev-parse', 'HEAD'], { encoding: 'utf8' }).trim();
const changed = execFileSync('git', ['diff', '--name-only', 'HEAD', '--', 'frontend'], { encoding: 'utf8' }).trim().split('\n').filter(Boolean);
const sources = new Map(changed.map(name => [resolve(root, name).replaceAll('\\', '/'), execFileSync('git', ['show', `${revision}:${name}`], { encoding: 'utf8' })]));
const loaded = new Set();
process.chdir(resolve(root, 'frontend'));
const context = await startVitest('test', ['src/pages/learner/__tests__/pages.test.tsx', 'src/pages/learner/home/StudentHomeHeader.test.tsx'], {
  root: resolve(root, 'frontend'), config: resolve(root, 'frontend/vitest.config.ts'),
  run: true, maxWorkers: 1, reporters: ['json'], outputFile: resolve(output, 'frontend-head-results.json'),
}, { plugins: [{ name: 'committed-source-evidence', enforce: 'pre', load(id) {
  const path = id.split('?')[0].replaceAll('\\', '/');
  if (sources.has(path)) { loaded.add(relative(root, path)); return sources.get(path); }
} }] });
writeFileSync(resolve(output, 'frontend-head-provenance.json'), JSON.stringify({ revision, overridden: [...loaded], changed, source: 'HEAD in-memory; checkout unchanged' }, null, 2));
await context.close();
