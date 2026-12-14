import { defineConfig, mergeConfig } from 'vite';
import base from './vitest.config';

// Run only through the disposable PostgreSQL runner, which supplies a private
// loopback HTTP fixture. Normal unit tests do not start application servers.
export default mergeConfig(base, defineConfig({ test: {
  include: ['scripts/weeklyReading.http.tsx'], maxWorkers: 1, testTimeout: 30000,
} }));
