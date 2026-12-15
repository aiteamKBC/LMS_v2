import { afterEach, describe, expect, it, vi } from 'vitest';
afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });
describe('Studio pilot enablement', () => {
  it.each([
    { dev: true, flag: undefined, enabled: true },
    { dev: true, flag: '0', enabled: false },
    { dev: false, flag: undefined, enabled: false },
    { dev: false, flag: '1', enabled: true },
  ])('DEV=$dev, flag=$flag enables=$enabled', async ({ dev, flag, enabled }) => {
    vi.resetModules(); vi.stubEnv('DEV', dev); vi.stubEnv('VITE_LEARNER_STUDIO_PREVIEW', flag);
    expect((await import('../studioModel')).STUDIO_PREVIEW_ENABLED).toBe(enabled);
    const routes = (await import('@/router/studentWorkspaceRoutes')).studentWorkspaceRoutes;
    expect(routes.some(route => route.path === '/learner/studio-preview/*')).toBe(enabled);
    expect(routes.some(route => route.path === '/workspace/learner')).toBe(true);
  });
});
