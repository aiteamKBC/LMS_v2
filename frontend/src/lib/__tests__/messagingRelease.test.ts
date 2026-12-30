import { afterEach, expect, it, vi } from 'vitest';

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

const links = async () => {
  vi.resetModules();
  const { roleNavMap } = await import('@/mocks/navigation');
  return ['coach', 'learner', 'apprentice', 'compliance'].flatMap(role => roleNavMap[role].items.map(item => item.href));
};

it('shows no messaging or group checks link until the site is built with them', async () => {
  vi.stubEnv('VITE_COACH_MESSAGING', '');
  vi.stubEnv('VITE_LEARNER_MESSAGING', '');
  vi.stubEnv('VITE_GROUP_CHECKS', '');
  expect((await links()).filter(href => /messages|group-checks/.test(href ?? ''))).toEqual([]);
  vi.stubEnv('VITE_COACH_MESSAGING', 'true');
  vi.stubEnv('VITE_LEARNER_MESSAGING', 'true');
  vi.stubEnv('VITE_GROUP_CHECKS', 'true');
  expect((await links()).filter(href => /messages|group-checks/.test(href ?? ''))).toEqual(['/coach/messages', '/learner/messages', '/users/group-checks', '/users/group-checks']);
}, 30_000);
